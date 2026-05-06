from __future__ import annotations

import subprocess
import unittest
from unittest.mock import patch

import path_bootstrap  # noqa: F401

from docker_diagnostics_mcp.docker_client import DockerClient, DockerError


class DockerClientTests(unittest.TestCase):
    def test_run_uses_argument_list_without_shell(self) -> None:
        client = DockerClient()
        completed = subprocess.CompletedProcess(
            args=["docker", "ps"],
            returncode=0,
            stdout="ok",
            stderr="",
        )

        with patch("shutil.which", return_value="docker"), patch(
            "subprocess.run", return_value=completed
        ) as run:
            result = client.run("ps", "--format", "{{json .}}")

        self.assertEqual(result.stdout, "ok")
        self.assertEqual(
            run.call_args.kwargs,
            {
                "check": False,
                "capture_output": True,
                "text": True,
                "timeout": 30,
            },
        )
        self.assertEqual(run.call_args.args[0], ["docker", "ps", "--format", "{{json .}}"])

    def test_json_lines_rejects_invalid_json(self) -> None:
        client = DockerClient()

        with patch.object(client, "run", return_value=type("Result", (), {"stdout": "not-json"})()):
            with self.assertRaises(DockerError):
                client.json_lines("ps")


if __name__ == "__main__":
    unittest.main()
