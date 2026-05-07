# Docker Buddy MCP

A Python MCP server that exposes Docker diagnostics as conversational tools.

The first scaffold focuses on useful read-only operations:

- List containers
- Inspect a container
- Check container resource usage
- Tail container logs
- Diagnose a container from inspect, stats, and recent logs
- Diagnose and rank all containers
- Discover and diagnose Docker Compose projects
- Summarize Docker disk usage
- Preview or confirm image pruning

## Requirements

- Python 3.11+
- Docker CLI installed and available on `PATH`
- Docker daemon running

## Install

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
```

## Run

```powershell
docker-buddy-mcp
```

Or:

```powershell
python -m docker_buddy_mcp.server
```

To enable pruning in a local test session:

```powershell
$env:DOCKER_BUDDY_ALLOW_MUTATIONS = "true"
docker-buddy-mcp
```

## Test

```powershell
$env:PYTHONDONTWRITEBYTECODE = "1"
python -m unittest discover -s tests -v
```

To test the installed package:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Security Model

- Docker commands are executed with argument lists, not a shell.
- Container references are validated before they are passed to Docker.
- Log output is tail-limited and capped to avoid oversized responses.
- Pruning previews by default.
- Confirmed pruning requires both `confirm=true` and
  `DOCKER_BUDDY_ALLOW_MUTATIONS=true`.

## Tools

### `list_containers`

Lists Docker containers. Pass `all=true` to include stopped containers.

### `inspect_container`

Returns a normalized summary from `docker inspect`.

### `container_stats`

Returns one-shot resource usage from `docker stats --no-stream`. Pass a
container name or id to narrow the result.

### `tail_logs`

Returns recent logs for a container.

### `diagnose_container`

Combines `docker inspect`, `docker stats --no-stream`, and recent logs into a
single read-only diagnosis. The response includes a short summary with severity,
issues, recommendations, plus the underlying inspect, stats, and log evidence.

### `diagnose_all_containers`

Scans containers from `docker ps --all`, diagnoses each one, and returns a
ranked health summary. Critical containers appear first, then warnings, then
healthy containers.

Parameters:

- `tail`: recent log lines per container, capped at 100 for this aggregate tool.
- `include_ok`: include healthy containers in the response.
- `include_logs`: include per-container log excerpts in the response.
- `limit`: maximum containers to scan, capped at 100.

### `list_compose_projects`

Discovers Docker Compose projects from container labels and groups them by
service. Includes project working directory and compose config file labels when
Docker exposes them.

### `compose_project_status`

Returns service and container status for one Compose project. Pass the Compose
project name, such as `hermes` or `openclaw`.

### `diagnose_compose_project`

Diagnoses every container in a Compose project and ranks service containers by
severity. Parameters:

- `project`: Docker Compose project name.
- `tail`: recent log lines per container, capped at 100.
- `include_logs`: include per-container log excerpts in the response.

### `docker_disk_usage`

Summarizes Docker disk usage with `docker system df`.

### `prune_images`

Defaults to preview mode. To actually prune images, call with `confirm=true`.
Mutating actions are also disabled unless the server environment includes
`DOCKER_BUDDY_ALLOW_MUTATIONS=true`.

When `dangling_only=false`, Docker will prune all unused images.

## Example MCP Config

```json
{
  "mcpServers": {
    "docker-buddy": {
      "command": "docker-buddy-mcp"
    }
  }
}
```
