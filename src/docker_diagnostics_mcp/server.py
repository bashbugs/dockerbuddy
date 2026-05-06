from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from docker_diagnostics_mcp.docker_client import DockerClient
from docker_diagnostics_mcp.tools import (
    container_stats_tool,
    diagnose_container_tool,
    docker_disk_usage_tool,
    inspect_container_tool,
    list_containers_tool,
    prune_images_tool,
    tail_logs_tool,
)


mcp = FastMCP("docker-diagnostics")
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
