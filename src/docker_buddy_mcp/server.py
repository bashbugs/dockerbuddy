from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from docker_buddy_mcp.docker_client import DockerClient
from docker_buddy_mcp.tools import (
    compose_project_status_tool,
    container_stats_tool,
    diagnose_all_containers_tool,
    diagnose_compose_project_tool,
    diagnose_container_tool,
    docker_disk_usage_tool,
    inspect_container_tool,
    list_compose_projects_tool,
    list_containers_tool,
    prune_images_tool,
    tail_logs_tool,
)


mcp = FastMCP("docker-buddy")
docker = DockerClient()


@mcp.tool()
def list_containers(all: bool = False) -> dict[str, Any]:
    """List Docker containers, optionally including stopped containers."""
    return list_containers_tool(docker, all=all)


@mcp.tool()
def inspect_container(container: str) -> dict[str, Any]:
    """Inspect one container and return a normalized operational summary."""
    return inspect_container_tool(docker, container=container)


@mcp.tool()
def container_stats(container: str | None = None) -> dict[str, Any]:
    """Return one-shot CPU, memory, network, and block I/O usage."""
    return container_stats_tool(docker, container=container)


@mcp.tool()
def tail_logs(
    container: str,
    tail: int = 100,
    since: str | None = None,
    timestamps: bool = False,
) -> dict[str, Any]:
    """Return recent logs for a container."""
    return tail_logs_tool(
        docker,
        container=container,
        tail=tail,
        since=since,
        timestamps=timestamps,
    )


@mcp.tool()
def diagnose_container(container: str, tail: int = 100) -> dict[str, Any]:
    """Combine inspect, stats, and recent logs into a container diagnosis."""
    return diagnose_container_tool(docker, container=container, tail=tail)


@mcp.tool()
def diagnose_all_containers(
    tail: int = 25,
    include_ok: bool = True,
    include_logs: bool = False,
    limit: int = 50,
) -> dict[str, Any]:
    """Diagnose all containers and return a ranked health summary."""
    return diagnose_all_containers_tool(
        docker,
        tail=tail,
        include_ok=include_ok,
        include_logs=include_logs,
        limit=limit,
    )


@mcp.tool()
def list_compose_projects() -> dict[str, Any]:
    """List Docker Compose projects discovered from container labels."""
    return list_compose_projects_tool(docker)


@mcp.tool()
def compose_project_status(project: str) -> dict[str, Any]:
    """Return service and container status for one Docker Compose project."""
    return compose_project_status_tool(docker, project=project)


@mcp.tool()
def diagnose_compose_project(
    project: str,
    tail: int = 25,
    include_logs: bool = False,
) -> dict[str, Any]:
    """Diagnose all containers in one Docker Compose project."""
    return diagnose_compose_project_tool(
        docker,
        project=project,
        tail=tail,
        include_logs=include_logs,
    )


@mcp.tool()
def docker_disk_usage(verbose: bool = False) -> dict[str, Any]:
    """Summarize Docker disk usage from docker system df."""
    return docker_disk_usage_tool(docker, verbose=verbose)


@mcp.tool()
def prune_images(
    dangling_only: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """Preview or prune unused Docker images. Set confirm=true to prune."""
    return prune_images_tool(docker, dangling_only=dangling_only, confirm=confirm)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
