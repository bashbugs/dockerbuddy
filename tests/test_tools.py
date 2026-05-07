from __future__ import annotations

import os
import unittest

import path_bootstrap  # noqa: F401

from docker_buddy_mcp.docker_client import DockerResult
from docker_buddy_mcp.tools import (
    MUTATIONS_ENV_VAR,
    compose_project_status_tool,
    diagnose_all_containers_tool,
    diagnose_compose_project_tool,
    diagnose_container_tool,
    inspect_container_tool,
    list_compose_projects_tool,
    prune_images_tool,
    tail_logs_tool,
    validate_container_ref,
)


class FakeDockerClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[str, ...], int | None]] = []
        self.lines: list[dict[str, str]] = []
        self.line_responses: list[list[dict[str, str]]] = []
        self.document = None
        self.document_responses = []
        self.result = DockerResult(["docker"], "", "")
        self.result_responses: list[DockerResult] = []

    def json_lines(self, *args: str) -> list[dict[str, str]]:
        self.calls.append(("json_lines", args, None))
        if self.line_responses:
            return self.line_responses.pop(0)
        return self.lines

    def json_document(self, *args: str):
        self.calls.append(("json_document", args, None))
        if self.document_responses:
            return self.document_responses.pop(0)
        return self.document

    def run(self, *args: str, timeout_seconds: int | None = None) -> DockerResult:
        self.calls.append(("run", args, timeout_seconds))
        if self.result_responses:
            return self.result_responses.pop(0)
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

    def test_diagnose_container_skips_stats_for_stopped_container(self) -> None:
        client = FakeDockerClient()
        client.document = [
            {
                "Id": "abc",
                "Name": "/worker",
                "Config": {"Image": "busybox"},
                "State": {"Status": "exited", "Running": False, "ExitCode": 1},
                "HostConfig": {"RestartPolicy": {"Name": "no"}},
                "NetworkSettings": {"Networks": {}, "Ports": {}},
                "Mounts": [],
                "RestartCount": 0,
            }
        ]
        client.result = DockerResult(["docker"], "failed startup", "")

        response = diagnose_container_tool(client, "worker", tail=10)

        self.assertTrue(response["ok"])
        self.assertEqual(response["data"]["summary"]["severity"], "critical")
        self.assertEqual(
            client.calls,
            [
                ("json_document", ("inspect", "worker"), None),
                ("run", ("logs", "--tail", "10", "worker"), 15),
            ],
        )

    def test_diagnose_all_containers_ranks_and_summarizes(self) -> None:
        client = FakeDockerClient()
        client.line_responses = [
            [
                {"ID": "aaa111", "Names": "ok-web"},
                {"ID": "bbb222", "Names": "bad-worker"},
            ],
            [{"CPUPerc": "1.00%", "MemPerc": "2.00%", "Name": "ok-web"}],
        ]
        client.document_responses = [
            [
                {
                    "Id": "aaa111",
                    "Name": "/ok-web",
                    "Config": {"Image": "nginx"},
                    "State": {"Status": "running", "Running": True, "Health": {"Status": "healthy"}},
                    "HostConfig": {"RestartPolicy": {"Name": "always"}},
                    "NetworkSettings": {"Networks": {"bridge": {}}, "Ports": {}},
                    "Mounts": [],
                    "RestartCount": 0,
                }
            ],
            [
                {
                    "Id": "bbb222",
                    "Name": "/bad-worker",
                    "Config": {"Image": "busybox"},
                    "State": {"Status": "exited", "Running": False, "ExitCode": 1},
                    "HostConfig": {"RestartPolicy": {"Name": "no"}},
                    "NetworkSettings": {"Networks": {}, "Ports": {}},
                    "Mounts": [],
                    "RestartCount": 0,
                }
            ],
        ]
        client.result_responses = [
            DockerResult(["docker"], "normal startup", ""),
            DockerResult(["docker"], "fatal: failed startup", ""),
        ]

        response = diagnose_all_containers_tool(client, tail=10)

        self.assertTrue(response["ok"])
        self.assertEqual(response["data"]["summary"]["highest_severity"], "critical")
        self.assertEqual(response["data"]["summary"]["total_containers"], 2)
        self.assertEqual(response["data"]["containers"][0]["name"], "bad-worker")
        self.assertEqual(response["data"]["containers"][0]["severity"], "critical")

    def test_list_compose_projects_groups_services(self) -> None:
        client = FakeDockerClient()
        client.line_responses = [
            [
                {"ID": "aaa111", "Names": "demo-web-1"},
                {"ID": "bbb222", "Names": "demo-db-1"},
            ]
        ]
        client.document_responses = [
            [
                {
                    "Id": "aaa111",
                    "Name": "/demo-web-1",
                    "Config": {
                        "Image": "nginx",
                        "Labels": {
                            "com.docker.compose.project": "demo",
                            "com.docker.compose.service": "web",
                            "com.docker.compose.project.config_files": "/app/docker-compose.yml",
                            "com.docker.compose.project.working_dir": "/app",
                        },
                    },
                    "State": {"Status": "running", "Running": True},
                    "HostConfig": {},
                    "NetworkSettings": {"Networks": {}, "Ports": {}},
                    "Mounts": [],
                    "RestartCount": 0,
                }
            ],
            [
                {
                    "Id": "bbb222",
                    "Name": "/demo-db-1",
                    "Config": {
                        "Image": "postgres",
                        "Labels": {
                            "com.docker.compose.project": "demo",
                            "com.docker.compose.service": "db",
                        },
                    },
                    "State": {"Status": "exited", "Running": False},
                    "HostConfig": {},
                    "NetworkSettings": {"Networks": {}, "Ports": {}},
                    "Mounts": [],
                    "RestartCount": 0,
                }
            ],
        ]

        response = list_compose_projects_tool(client)

        self.assertTrue(response["ok"])
        self.assertEqual(response["data"]["projects"][0]["project"], "demo")
        self.assertEqual(response["data"]["projects"][0]["containers"], 2)
        self.assertEqual(response["data"]["projects"][0]["running"], 1)
        self.assertEqual(
            [service["service"] for service in response["data"]["projects"][0]["services"]],
            ["db", "web"],
        )

    def test_compose_project_status_filters_and_groups(self) -> None:
        client = FakeDockerClient()
        client.line_responses = [[{"ID": "aaa111", "Names": "demo-web-1"}]]
        client.document_responses = [
            [
                {
                    "Id": "aaa111",
                    "Name": "/demo-web-1",
                    "Config": {
                        "Image": "nginx",
                        "Labels": {
                            "com.docker.compose.project": "demo",
                            "com.docker.compose.service": "web",
                        },
                    },
                    "State": {"Status": "running", "Running": True, "Health": {"Status": "healthy"}},
                    "HostConfig": {},
                    "NetworkSettings": {"Networks": {}, "Ports": {"80/tcp": None}},
                    "Mounts": [],
                    "RestartCount": 0,
                }
            ]
        ]

        response = compose_project_status_tool(client, "demo")

        self.assertTrue(response["ok"])
        self.assertEqual(response["data"]["project"], "demo")
        self.assertEqual(response["data"]["summary"]["services"], 1)
        self.assertEqual(response["data"]["summary"]["highest_severity"], "ok")
        self.assertEqual(
            client.calls[0],
            (
                "json_lines",
                (
                    "ps",
                    "--all",
                    "--filter",
                    "label=com.docker.compose.project=demo",
                    "--format",
                    "{{json .}}",
                ),
                None,
            ),
        )

    def test_diagnose_compose_project_ranks_services(self) -> None:
        client = FakeDockerClient()
        client.line_responses = [
            [
                {"ID": "aaa111", "Names": "demo-web-1"},
                {"ID": "bbb222", "Names": "demo-worker-1"},
            ],
            [{"CPUPerc": "1.00%", "MemPerc": "2.00%", "Name": "demo-web-1"}],
        ]
        healthy_web = {
            "Id": "aaa111",
            "Name": "/demo-web-1",
            "Config": {
                "Image": "nginx",
                "Labels": {
                    "com.docker.compose.project": "demo",
                    "com.docker.compose.service": "web",
                },
            },
            "State": {"Status": "running", "Running": True, "Health": {"Status": "healthy"}},
            "HostConfig": {},
            "NetworkSettings": {"Networks": {}, "Ports": {}},
            "Mounts": [],
            "RestartCount": 0,
        }
        failed_worker = {
            "Id": "bbb222",
            "Name": "/demo-worker-1",
            "Config": {
                "Image": "busybox",
                "Labels": {
                    "com.docker.compose.project": "demo",
                    "com.docker.compose.service": "worker",
                },
            },
            "State": {"Status": "exited", "Running": False, "ExitCode": 1},
            "HostConfig": {},
            "NetworkSettings": {"Networks": {}, "Ports": {}},
            "Mounts": [],
            "RestartCount": 0,
        }
        client.document_responses = [
            [healthy_web],
            [failed_worker],
            [healthy_web],
            [failed_worker],
        ]
        client.result_responses = [
            DockerResult(["docker"], "normal startup", ""),
            DockerResult(["docker"], "fatal: failed startup", ""),
        ]

        response = diagnose_compose_project_tool(client, "demo", tail=5)

        self.assertTrue(response["ok"])
        self.assertEqual(response["data"]["summary"]["highest_severity"], "critical")
        self.assertEqual(response["data"]["containers"][0]["service"], "worker")
        self.assertEqual(response["data"]["containers"][0]["severity"], "critical")


if __name__ == "__main__":
    unittest.main()
