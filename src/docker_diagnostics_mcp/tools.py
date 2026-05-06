from __future__ import annotations

import os
import re
from typing import Any

from docker_diagnostics_mcp.docker_client import DockerClient, DockerError


CONTAINER_REF_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
MAX_LOG_BYTES = 256_000
MUTATIONS_ENV_VAR = "DOCKER_DIAGNOSTICS_ALLOW_MUTATIONS"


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
        stats = client.json_lines(
            "stats",
            "--no-stream",
            "--format",
            "{{json .}}",
            container_ref,
        )
        logs_result = client.run("logs", "--tail", str(safe_tail), container_ref, timeout_seconds=15)
        logs, logs_truncated = truncate_text(logs_result.stdout)
        stderr, stderr_truncated = truncate_text(logs_result.stderr)
        summary = summarize_container_diagnosis(inspect_data, stats, logs, stderr)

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
