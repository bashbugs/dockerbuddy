from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any


class DockerError(RuntimeError):
    """Raised when the Docker CLI cannot complete a request."""


@dataclass(frozen=True)
class DockerResult:
    args: list[str]
    stdout: str
    stderr: str


class DockerClient:
    def __init__(self, executable: str = "docker", timeout_seconds: int = 30) -> None:
        self.executable = executable
        self.timeout_seconds = timeout_seconds

    def ensure_available(self) -> None:
        if shutil.which(self.executable) is None:
            raise DockerError(
                f"Could not find '{self.executable}' on PATH. Install Docker CLI or configure PATH."
            )

    def run(self, *args: str, timeout_seconds: int | None = None) -> DockerResult:
        self.ensure_available()
        command = [self.executable, *args]

        try:
            completed = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout_seconds or self.timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            raise DockerError(f"Docker command timed out: {' '.join(command)}") from exc
        except OSError as exc:
            raise DockerError(f"Failed to run Docker command: {exc}") from exc

        if completed.returncode != 0:
            detail = completed.stderr.strip() or completed.stdout.strip()
            raise DockerError(f"Docker command failed: {detail}")

        return DockerResult(command, completed.stdout, completed.stderr)

    def json_lines(self, *args: str) -> list[dict[str, Any]]:
        result = self.run(*args)
        records: list[dict[str, Any]] = []

        for line in result.stdout.splitlines():
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise DockerError(f"Docker returned invalid JSON: {line}") from exc

        return records

    def json_document(self, *args: str) -> Any:
        result = self.run(*args)
        if not result.stdout.strip():
            return None

        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise DockerError("Docker returned invalid JSON.") from exc
