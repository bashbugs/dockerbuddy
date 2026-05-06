from __future__ import annotations

import os
import unittest

import path_bootstrap  # noqa: F401

from docker_diagnostics_mcp.docker_client import DockerResult
from docker_diagnostics_mcp.tools import (
    MUTATIONS_ENV_VAR,
    diagnose_container_tool,
    inspect_container_tool,
    prune_images_tool,
    tail_logs_tool,
    validate_container_ref,
)


class FakeDockerClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[str, ...], int | None]] = []
        self.lines: list[dict[str, str]] = []
        self.document = None
        self.result = DockerResult(["docker"], "", "")

    def json_lines(self, *args: str) -> list[dict[str, str]]:
        self.calls.append(("json_lines", args, None))
        return self.lines

    def json_document(self, *args: str):
        self.calls.append(("json_document", args, None))
        return self.document

    def run(self, *args: str, timeout_seconds: int | None = None) -> DockerResult:
        self.calls.append(("run", args, timeout_seconds))
        return self.result


class ToolsTests(unittest.TestCase):
    def tearDown(self) -> None:
        os.environ.pop(MUTATIONS_ENV_VAR, None)

    def test_container_ref_rejects_option_injection(self) -> None:
        with self.assertRaises(Exception):
            validate_container_ref("--help")

    def test_tail_logs_clamps_tail_and_validates_container(self) -> None:
        client = FakeDockerClient()
        client.result = DockerResult(["docker"], "hello", "")

        response = tail_logs_tool(client, "web.1", tail=99999, since="10m", timestamps=True)

        self.assertTrue(response["ok"])
        self.assertEqual(response["data"]["tail"], 1000)
        self.assertEqual(
            client.calls[0],
            (
                "run",
                ("logs", "--tail", "1000", "--since", "10m", "--timestamps", "web.1"),
                15,
            ),
        )

    def test_tail_logs_truncates_large_output(self) -> None:
        client = FakeDockerClient()
        client.result = DockerResult(["docker"], "x" * 300_000, "")

        response = tail_logs_tool(client, "web", tail=10)

        self.assertTrue(response["ok"])
        self.assertTrue(response["data"]["truncated"])
        self.assertLess(len(response["data"]["logs"]), 300_000)

    def test_tail_logs_handles_missing_streams(self) -> None:
        client = FakeDockerClient()
        client.result = DockerResult(["docker"], None, None)  # type: ignore[arg-type]

        response = tail_logs_tool(client, "web", tail=10)

        self.assertTrue(response["ok"])
        self.assertEqual(response["data"]["logs"], "")
        self.assertEqual(response["data"]["stderr"], "")
        self.assertFalse(response["data"]["truncated"])

    def test_inspect_container_normalizes_response(self) -> None:
        client = FakeDockerClient()
        client.document = [
            {
                "Id": "abc",
                "Name": "/web",
                "Config": {"Image": "nginx", "Labels": {"app": "demo"}},
                "State": {"Status": "running", "Running": True, "Health": {"Status": "healthy"}},
                "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}},
                "NetworkSettings": {"Networks": {"bridge": {}}, "Ports": {"80/tcp": None}},
                "Mounts": [],
                "RestartCount": 2,
            }
        ]

        response = inspect_container_tool(client, "web")

        self.assertTrue(response["ok"])
        self.assertEqual(response["data"]["name"], "web")
        self.assertEqual(response["data"]["healthy"], "healthy")
        self.assertEqual(response["data"]["networks"], ["bridge"])

    def test_prune_preview_does_not_mutate(self) -> None:
        client = FakeDockerClient()
        client.lines = [{"Repository": "<none>", "Tag": "<none>"}]

        response = prune_images_tool(client, dangling_only=True, confirm=False)

        self.assertTrue(response["ok"])
        self.assertEqual(response["data"]["mode"], "preview")
        self.assertEqual(
            client.calls[0],
            (
                "json_lines",
                ("images", "--format", "{{json .}}", "--filter", "dangling=true"),
                None,
            ),
        )

    def test_prune_confirm_requires_environment_opt_in(self) -> None:
        client = FakeDockerClient()

        response = prune_images_tool(client, confirm=True)

        self.assertFalse(response["ok"])
        self.assertEqual(client.calls, [])

    def test_prune_confirm_runs_when_environment_opted_in(self) -> None:
        os.environ[MUTATIONS_ENV_VAR] = "true"
        client = FakeDockerClient()
        client.result = DockerResult(["docker"], "Deleted Images", "")

        response = prune_images_tool(client, dangling_only=False, confirm=True)

        self.assertTrue(response["ok"])
        self.assertEqual(response["data"]["mode"], "pruned")
        self.assertEqual(client.calls[0], ("run", ("image", "prune", "--force", "--all"), 120))

    def test_diagnose_container_combines_inspect_stats_and_logs(self) -> None:
        client = FakeDockerClient()
        client.document = [
            {
                "Id": "abc",
                "Name": "/web",
                "Config": {"Image": "nginx"},
                "State": {"Status": "running", "Running": True, "Health": {"Status": "unhealthy"}},
                "HostConfig": {"RestartPolicy": {"Name": "always"}},
                "NetworkSettings": {"Networks": {"bridge": {}}, "Ports": {}},
                "Mounts": [],
                "RestartCount": 3,
            }
        ]
        client.lines = [{"CPUPerc": "1.00%", "MemPerc": "2.00%", "Name": "web"}]
        client.result = DockerResult(["docker"], "fatal: failed to connect", "")

        response = diagnose_container_tool(client, "web", tail=50)

        self.assertTrue(response["ok"])
        self.assertEqual(response["data"]["container"], "web")
        self.assertEqual(response["data"]["summary"]["severity"], "critical")
        self.assertIn("inspect", response["data"])
        self.assertIn("stats", response["data"])
        self.assertEqual(response["data"]["logs"]["tail"], 50)
        self.assertEqual(
            client.calls,
            [
                ("json_document", ("inspect", "web"), None),
                ("json_lines", ("stats", "--no-stream", "--format", "{{json .}}", "web"), None),
                ("run", ("logs", "--tail", "50", "web"), 15),
            ],
        )


if __name__ == "__main__":
    unittest.main()
