from __future__ import annotations

import os
import re
from typing import Any

from docker_buddy_mcp.docker_client import DockerClient, DockerError


CONTAINER_REF_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
COMPOSE_PROJECT_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
MAX_LOG_BYTES = 256_000
MUTATIONS_ENV_VAR = "DOCKER_BUDDY_ALLOW_MUTATIONS"


def ok(data: Any) -> dict[str, Any]:
    return {"ok": True, "data": data}


def error(exc: Exception) -> dict[str, Any]:
    return {"ok": False, "error": str(exc)}


def validate_container_ref(container: str) -> str:
    candidate = container.strip()
    if not candidate:
        raise DockerError("Container name or id is required.")
    if not CONTAINER_REF_PATTERN.fullmatch(candidate):
        raise DockerError(
            "Container reference contains unsupported characters. Use a container name or id."
        )
    return candidate


def validate_since(since: str) -> str:
    candidate = since.strip()
    if not candidate:
        raise DockerError("Since value cannot be empty.")
    if len(candidate) > 80 or any(ord(character) < 32 for character in candidate):
        raise DockerError("Since value is too long or contains control characters.")
    return candidate


def validate_compose_project(project: str) -> str:
    candidate = project.strip()
    if not candidate:
        raise DockerError("Compose project name is required.")
    if not COMPOSE_PROJECT_PATTERN.fullmatch(candidate):
        raise DockerError(
            "Compose project contains unsupported characters. Use a Docker Compose project name."
        )
    return candidate


def mutations_enabled() -> bool:
    return os.getenv(MUTATIONS_ENV_VAR, "").lower() in {"1", "true", "yes"}


def clamp_tail(tail: int) -> int:
    return max(1, min(tail, 1000))


def truncate_text(text: str | None, max_bytes: int = MAX_LOG_BYTES) -> tuple[str, bool]:
    if text is None:
        return "", False

    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text, False

    truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return truncated, True


def normalize_container_inspect(raw: dict[str, Any]) -> dict[str, Any]:
    state = raw.get("State") or {}
    config = raw.get("Config") or {}
    host_config = raw.get("HostConfig") or {}
    network_settings = raw.get("NetworkSettings") or {}

    return {
        "id": raw.get("Id"),
        "name": (raw.get("Name") or "").lstrip("/"),
        "image": config.get("Image"),
        "created": raw.get("Created"),
        "status": state.get("Status"),
        "running": state.get("Running"),
        "healthy": (state.get("Health") or {}).get("Status"),
        "exit_code": state.get("ExitCode"),
        "started_at": state.get("StartedAt"),
        "finished_at": state.get("FinishedAt"),
        "restart_count": raw.get("RestartCount"),
        "restart_policy": host_config.get("RestartPolicy"),
        "ports": network_settings.get("Ports"),
        "networks": list((network_settings.get("Networks") or {}).keys()),
        "mounts": raw.get("Mounts") or [],
        "labels": config.get("Labels") or {},
    }


def summarize_container_diagnosis(
    inspect_data: dict[str, Any],
    stats: list[dict[str, Any]],
    logs: str,
    stderr: str,
) -> dict[str, Any]:
    issues: list[str] = []
    recommendations: list[str] = []
    status = inspect_data.get("status") or "unknown"
    healthy = inspect_data.get("healthy")
    restart_count = inspect_data.get("restart_count") or 0
    exit_code = inspect_data.get("exit_code")
    combined_logs = f"{logs}\n{stderr}".lower()

    if not inspect_data.get("running"):
        issues.append(f"Container is not running; status is '{status}'.")
        if exit_code not in (None, 0):
            issues.append(f"Last exit code was {exit_code}.")
        recommendations.append("Inspect recent logs and container exit details.")

    if healthy and healthy != "healthy":
        issues.append(f"Health check reports '{healthy}'.")
        recommendations.append("Review the container health check command and recent logs.")

    if restart_count:
        issues.append(f"Container has restarted {restart_count} time(s).")
        recommendations.append("Check startup logs and restart policy behavior.")

    if stats:
        stat = stats[0]
        memory_percent = stat.get("MemPerc")
        cpu_percent = stat.get("CPUPerc")
        if memory_percent:
            try:
                if float(memory_percent.rstrip("%")) >= 85:
                    issues.append(f"Memory usage is high at {memory_percent}.")
                    recommendations.append("Check memory limits, leaks, and recent workload changes.")
            except ValueError:
                pass
        if cpu_percent:
            try:
                if float(cpu_percent.rstrip("%")) >= 90:
                    issues.append(f"CPU usage is high at {cpu_percent}.")
                    recommendations.append("Check hot paths, busy loops, and incoming traffic.")
            except ValueError:
                pass

    error_markers = ["error", "exception", "failed", "fatal", "panic", "timeout", "refused"]
    matched_markers = [marker for marker in error_markers if marker in combined_logs]
    if matched_markers:
        issues.append(f"Recent logs contain warning markers: {', '.join(matched_markers)}.")
        recommendations.append("Read the returned recent logs for the first concrete failure message.")

    if not issues:
        issues.append("No obvious issues found in inspect data, one-shot stats, or recent logs.")
        recommendations.append("If symptoms persist, increase the log tail or inspect dependent services.")

    severity = "ok"
    if not inspect_data.get("running") or (healthy and healthy not in {"healthy", "starting"}):
        severity = "critical"
    elif restart_count or matched_markers:
        severity = "warning"
    elif stats:
        stat = stats[0]
        if (stat.get("MemPerc") or "").startswith(("8", "9")) or (stat.get("CPUPerc") or "").startswith("9"):
            severity = "warning"

    return {
        "severity": severity,
        "status": status,
        "issues": issues,
        "recommendations": list(dict.fromkeys(recommendations)),
    }


SEVERITY_ORDER = {"critical": 0, "warning": 1, "ok": 2}


def severity_sort_key(item: dict[str, Any]) -> tuple[int, str]:
    severity = item.get("severity") or "ok"
    name = item.get("name") or item.get("container") or ""
    return (SEVERITY_ORDER.get(severity, 99), name)


def compose_metadata_from_inspect(inspect_data: dict[str, Any]) -> dict[str, Any] | None:
    labels = inspect_data.get("labels") or {}
    project = labels.get("com.docker.compose.project")
    if not project:
        return None

    return {
        "project": project,
        "service": labels.get("com.docker.compose.service"),
        "container_number": labels.get("com.docker.compose.container-number"),
        "config_files": labels.get("com.docker.compose.project.config_files"),
        "working_dir": labels.get("com.docker.compose.project.working_dir"),
        "oneoff": labels.get("com.docker.compose.oneoff"),
    }


def list_containers_tool(client: DockerClient, all: bool = False) -> dict[str, Any]:
    args = ["ps", "--format", "{{json .}}"]
    if all:
        args.insert(1, "--all")

    try:
        return ok(client.json_lines(*args))
    except DockerError as exc:
        return error(exc)


def inspect_container_tool(client: DockerClient, container: str) -> dict[str, Any]:
    try:
        container_ref = validate_container_ref(container)
        raw = client.json_document("inspect", container_ref)
        if not raw:
            return ok(None)
        return ok(normalize_container_inspect(raw[0]))
    except DockerError as exc:
        return error(exc)


def container_stats_tool(client: DockerClient, container: str | None = None) -> dict[str, Any]:
    args = ["stats", "--no-stream", "--format", "{{json .}}"]

    try:
        if container:
            args.append(validate_container_ref(container))
        return ok(client.json_lines(*args))
    except DockerError as exc:
        return error(exc)


def tail_logs_tool(
    client: DockerClient,
    container: str,
    tail: int = 100,
    since: str | None = None,
    timestamps: bool = False,
) -> dict[str, Any]:
    try:
        container_ref = validate_container_ref(container)
        safe_tail = clamp_tail(tail)
        args = ["logs", "--tail", str(safe_tail)]

        if since:
            args.extend(["--since", validate_since(since)])
        if timestamps:
            args.append("--timestamps")

        args.append(container_ref)
        result = client.run(*args, timeout_seconds=15)
        logs, logs_truncated = truncate_text(result.stdout)
        stderr, stderr_truncated = truncate_text(result.stderr)
        return ok(
            {
                "container": container_ref,
                "tail": safe_tail,
                "logs": logs,
                "stderr": stderr,
                "truncated": logs_truncated or stderr_truncated,
            }
        )
    except DockerError as exc:
        return error(exc)


def diagnose_container_tool(
    client: DockerClient,
    container: str,
    tail: int = 100,
) -> dict[str, Any]:
    try:
        container_ref = validate_container_ref(container)
        safe_tail = clamp_tail(tail)
        raw = client.json_document("inspect", container_ref)
        if not raw:
            raise DockerError("Container was not found.")

        inspect_data = normalize_container_inspect(raw[0])
        stats: list[dict[str, Any]] = []
        collection_errors: list[str] = []

        if inspect_data.get("running"):
            try:
                stats = client.json_lines(
                    "stats",
                    "--no-stream",
                    "--format",
                    "{{json .}}",
                    container_ref,
                )
            except DockerError as exc:
                collection_errors.append(f"Could not collect stats: {exc}")

        try:
            logs_result = client.run("logs", "--tail", str(safe_tail), container_ref, timeout_seconds=15)
        except DockerError as exc:
            collection_errors.append(f"Could not collect logs: {exc}")
            logs_result = None

        logs_stdout = logs_result.stdout if logs_result else ""
        logs_stderr = logs_result.stderr if logs_result else ""
        logs, logs_truncated = truncate_text(logs_stdout)
        stderr, stderr_truncated = truncate_text(logs_stderr)
        summary = summarize_container_diagnosis(inspect_data, stats, logs, stderr)
        if collection_errors:
            summary["issues"].extend(collection_errors)
            if summary["severity"] == "ok":
                summary["severity"] = "warning"

        return ok(
            {
                "container": container_ref,
                "summary": summary,
                "inspect": inspect_data,
                "stats": stats,
                "logs": {
                    "tail": safe_tail,
                    "stdout": logs,
                    "stderr": stderr,
                    "truncated": logs_truncated or stderr_truncated,
                },
            }
        )
    except DockerError as exc:
        return error(exc)


def diagnose_all_containers_tool(
    client: DockerClient,
    tail: int = 25,
    include_ok: bool = True,
    include_logs: bool = False,
    limit: int = 50,
) -> dict[str, Any]:
    try:
        safe_tail = min(clamp_tail(tail), 100)
        safe_limit = max(1, min(limit, 100))
        containers = client.json_lines("ps", "--all", "--format", "{{json .}}")
        diagnostics: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        for container in containers[:safe_limit]:
            container_ref = container.get("Names") or container.get("ID")
            if not container_ref:
                errors.append({"container": "<unknown>", "error": "Container has no name or id."})
                continue

            diagnosis = diagnose_container_tool(client, container_ref, tail=safe_tail)
            if not diagnosis["ok"]:
                errors.append({"container": container_ref, "error": diagnosis["error"]})
                continue

            data = diagnosis["data"]
            summary = data["summary"]
            inspect_data = data["inspect"]
            item = {
                "container": data["container"],
                "id": inspect_data.get("id"),
                "name": inspect_data.get("name"),
                "image": inspect_data.get("image"),
                "severity": summary.get("severity"),
                "status": summary.get("status"),
                "running": inspect_data.get("running"),
                "healthy": inspect_data.get("healthy"),
                "restart_count": inspect_data.get("restart_count"),
                "issues": summary.get("issues", []),
                "recommendations": summary.get("recommendations", []),
                "stats": data.get("stats", []),
            }
            if include_logs:
                item["logs"] = data.get("logs")

            if include_ok or item["severity"] != "ok":
                diagnostics.append(item)

        diagnostics.sort(key=severity_sort_key)
        counts = {"critical": 0, "warning": 0, "ok": 0}
        for item in diagnostics:
            severity = item.get("severity") or "ok"
            if severity in counts:
                counts[severity] += 1

        highest_severity = "ok"
        if counts["critical"]:
            highest_severity = "critical"
        elif counts["warning"]:
            highest_severity = "warning"

        return ok(
            {
                "summary": {
                    "highest_severity": highest_severity,
                    "total_containers": len(containers),
                    "scanned": min(len(containers), safe_limit),
                    "returned": len(diagnostics),
                    "counts": counts,
                    "errors": len(errors),
                },
                "containers": diagnostics,
                "errors": errors,
            }
        )
    except DockerError as exc:
        return error(exc)


def list_compose_projects_tool(client: DockerClient) -> dict[str, Any]:
    try:
        containers = client.json_lines("ps", "--all", "--format", "{{json .}}")
        projects: dict[str, dict[str, Any]] = {}
        errors: list[dict[str, str]] = []

        for container in containers:
            container_ref = container.get("Names") or container.get("ID")
            if not container_ref:
                continue

            try:
                raw = client.json_document("inspect", container_ref)
            except DockerError as exc:
                errors.append({"container": container_ref, "error": str(exc)})
                continue
            if not raw:
                continue

            inspect_data = normalize_container_inspect(raw[0])
            compose = compose_metadata_from_inspect(inspect_data)
            if not compose:
                continue

            project_name = compose["project"]
            project = projects.setdefault(
                project_name,
                {
                    "project": project_name,
                    "config_files": compose.get("config_files"),
                    "working_dir": compose.get("working_dir"),
                    "services": {},
                    "containers": 0,
                    "running": 0,
                    "stopped": 0,
                    "unhealthy": 0,
                },
            )
            service_name = compose.get("service") or "<unknown>"
            service = project["services"].setdefault(
                service_name,
                {"service": service_name, "containers": 0, "running": 0, "stopped": 0, "unhealthy": 0},
            )

            project["containers"] += 1
            service["containers"] += 1
            if inspect_data.get("running"):
                project["running"] += 1
                service["running"] += 1
            else:
                project["stopped"] += 1
                service["stopped"] += 1
            if inspect_data.get("healthy") and inspect_data.get("healthy") != "healthy":
                project["unhealthy"] += 1
                service["unhealthy"] += 1

        result = []
        for project in projects.values():
            project["services"] = sorted(project["services"].values(), key=lambda item: item["service"])
            result.append(project)

        result.sort(key=lambda item: item["project"])
        return ok({"projects": result, "errors": errors})
    except DockerError as exc:
        return error(exc)


def compose_project_status_tool(client: DockerClient, project: str) -> dict[str, Any]:
    try:
        project_name = validate_compose_project(project)
        containers = client.json_lines(
            "ps",
            "--all",
            "--filter",
            f"label=com.docker.compose.project={project_name}",
            "--format",
            "{{json .}}",
        )
        services: dict[str, dict[str, Any]] = {}
        container_items: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        for container in containers:
            container_ref = container.get("Names") or container.get("ID")
            if not container_ref:
                continue

            try:
                raw = client.json_document("inspect", container_ref)
            except DockerError as exc:
                errors.append({"container": container_ref, "error": str(exc)})
                continue
            if not raw:
                continue

            inspect_data = normalize_container_inspect(raw[0])
            compose = compose_metadata_from_inspect(inspect_data)
            if not compose or compose.get("project") != project_name:
                continue

            service_name = compose.get("service") or "<unknown>"
            item = {
                "container": container_ref,
                "id": inspect_data.get("id"),
                "name": inspect_data.get("name"),
                "service": service_name,
                "image": inspect_data.get("image"),
                "status": inspect_data.get("status"),
                "running": inspect_data.get("running"),
                "healthy": inspect_data.get("healthy"),
                "restart_count": inspect_data.get("restart_count"),
                "ports": inspect_data.get("ports"),
            }
            container_items.append(item)

            service = services.setdefault(
                service_name,
                {"service": service_name, "containers": 0, "running": 0, "stopped": 0, "unhealthy": 0},
            )
            service["containers"] += 1
            if inspect_data.get("running"):
                service["running"] += 1
            else:
                service["stopped"] += 1
            if inspect_data.get("healthy") and inspect_data.get("healthy") != "healthy":
                service["unhealthy"] += 1

        if not container_items:
            raise DockerError(f"No Docker Compose containers found for project '{project_name}'.")

        total = len(container_items)
        running = sum(1 for item in container_items if item["running"])
        stopped = total - running
        unhealthy = sum(1 for item in container_items if item["healthy"] and item["healthy"] != "healthy")
        highest_severity = "ok"
        if stopped or unhealthy:
            highest_severity = "critical"

        container_items.sort(key=lambda item: (item["service"], item["name"] or item["container"]))
        service_items = sorted(services.values(), key=lambda item: item["service"])
        return ok(
            {
                "project": project_name,
                "summary": {
                    "highest_severity": highest_severity,
                    "services": len(service_items),
                    "containers": total,
                    "running": running,
                    "stopped": stopped,
                    "unhealthy": unhealthy,
                    "errors": len(errors),
                },
                "services": service_items,
                "containers": container_items,
                "errors": errors,
            }
        )
    except DockerError as exc:
        return error(exc)


def diagnose_compose_project_tool(
    client: DockerClient,
    project: str,
    tail: int = 25,
    include_logs: bool = False,
) -> dict[str, Any]:
    try:
        project_name = validate_compose_project(project)
        status = compose_project_status_tool(client, project_name)
        if not status["ok"]:
            raise DockerError(status["error"])

        safe_tail = min(clamp_tail(tail), 100)
        diagnostics: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        for container in status["data"]["containers"]:
            container_ref = container.get("name") or container.get("container")
            diagnosis = diagnose_container_tool(client, container_ref, tail=safe_tail)
            if not diagnosis["ok"]:
                errors.append({"container": container_ref, "error": diagnosis["error"]})
                continue

            data = diagnosis["data"]
            summary = data["summary"]
            inspect_data = data["inspect"]
            item = {
                "container": data["container"],
                "id": inspect_data.get("id"),
                "name": inspect_data.get("name"),
                "service": container.get("service"),
                "image": inspect_data.get("image"),
                "severity": summary.get("severity"),
                "status": summary.get("status"),
                "running": inspect_data.get("running"),
                "healthy": inspect_data.get("healthy"),
                "restart_count": inspect_data.get("restart_count"),
                "issues": summary.get("issues", []),
                "recommendations": summary.get("recommendations", []),
                "stats": data.get("stats", []),
            }
            if include_logs:
                item["logs"] = data.get("logs")
            diagnostics.append(item)

        diagnostics.sort(key=severity_sort_key)
        counts = {"critical": 0, "warning": 0, "ok": 0}
        for item in diagnostics:
            severity = item.get("severity") or "ok"
            if severity in counts:
                counts[severity] += 1

        highest_severity = "ok"
        if counts["critical"]:
            highest_severity = "critical"
        elif counts["warning"]:
            highest_severity = "warning"

        return ok(
            {
                "project": project_name,
                "summary": {
                    "highest_severity": highest_severity,
                    "services": status["data"]["summary"]["services"],
                    "containers": len(diagnostics),
                    "counts": counts,
                    "errors": len(errors) + status["data"]["summary"]["errors"],
                },
                "services": status["data"]["services"],
                "containers": diagnostics,
                "errors": [*status["data"]["errors"], *errors],
            }
        )
    except DockerError as exc:
        return error(exc)


def docker_disk_usage_tool(client: DockerClient, verbose: bool = False) -> dict[str, Any]:
    try:
        if verbose:
            result = client.run("system", "df", "--verbose")
            summary, truncated = truncate_text(result.stdout)
            return ok({"format": "text", "summary": summary, "truncated": truncated})

        records = client.json_lines("system", "df", "--format", "{{json .}}")
        return ok({"format": "json", "summary": records})
    except DockerError as exc:
        return error(exc)


def prune_images_tool(
    client: DockerClient,
    dangling_only: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    try:
        if not confirm:
            filters = ["dangling=true"] if dangling_only else []
            args = ["images", "--format", "{{json .}}"]
            for image_filter in filters:
                args.extend(["--filter", image_filter])

            candidates = client.json_lines(*args)
            message = (
                "Call again with confirm=true to prune these dangling images."
                if dangling_only
                else (
                    "Docker CLI does not provide an exact dry-run for all unused images. "
                    "This lists local images; confirm=true will run 'docker image prune --all --force'."
                )
            )
            return ok(
                {
                    "mode": "preview",
                    "dangling_only": dangling_only,
                    "candidate_count": len(candidates),
                    "candidates": candidates,
                    "message": message,
                }
            )

        if not mutations_enabled():
            raise DockerError(
                f"Mutating Docker actions are disabled. Set {MUTATIONS_ENV_VAR}=true to enable pruning."
            )

        args = ["image", "prune", "--force"]
        if not dangling_only:
            args.append("--all")

        result = client.run(*args, timeout_seconds=120)
        output, truncated = truncate_text(result.stdout)
        return ok(
            {
                "mode": "pruned",
                "dangling_only": dangling_only,
                "output": output,
                "truncated": truncated,
            }
        )
    except DockerError as exc:
        return error(exc)
