#!/usr/bin/env python3

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import run_bazel_with_buildbuddy


class RunBazelWithBuildBuddyTest(unittest.TestCase):
    def github_env(
        self,
        temp_dir: str,
        *,
        repository: str = "openai/codex",
        fork: bool = False,
        event_name: str = "pull_request",
    ) -> dict[str, str]:
        event_path = Path(temp_dir) / "event.json"
        event_path.write_text(
            json.dumps({"pull_request": {"head": {"repo": {"fork": fork}}}}),
            encoding="utf-8",
        )
        return {
            "BUILDBUDDY_API_KEY": "token",
            "GITHUB_ACTIONS": "true",
            "GITHUB_EVENT_NAME": event_name,
            "GITHUB_EVENT_PATH": str(event_path),
            "GITHUB_REPOSITORY": repository,
        }

    def test_keyless_invocation_drops_remote_ci_configuration(self) -> None:
        self.assertIsNone(
            run_bazel_with_buildbuddy.remote_config(
                ["build", "--config=ci-linux", "//codex-rs/cli:codex"],
                {},
            )
        )
        self.assertEqual(
            run_bazel_with_buildbuddy.bazel_args_with_remote_config(
                ["build", "--config=ci-linux", "--", "//codex-rs/cli:codex"],
                {},
            ),
            ["build", "--", "//codex-rs/cli:codex"],
        )

    def test_program_arguments_after_separator_do_not_select_or_lose_rbe(self) -> None:
        args = ["run", "//codex-rs/cli:codex", "--", "--config=remote"]

        self.assertEqual(
            run_bazel_with_buildbuddy.bazel_args_with_remote_config(args, {}),
            args,
        )
        self.assertEqual(
            run_bazel_with_buildbuddy.remote_config(
                args, {"BUILDBUDDY_API_KEY": "fork-token"}
            ),
            "buildbuddy-generic",
        )

    def test_keyless_github_build_keeps_explicit_limits_after_local_defaults(
        self,
    ) -> None:
        self.assertEqual(
            run_bazel_with_buildbuddy.bazel_args_with_remote_config(
                [
                    "build",
                    "--config=ci-linux",
                    "--jobs=6",
                    "--",
                    "//codex-rs/cli:codex",
                ],
                {"GITHUB_ACTIONS": "true"},
            ),
            [
                "build",
                "--config=ci-local",
                "--jobs=6",
                "--",
                "//codex-rs/cli:codex",
            ],
        )

    def test_native_linux_finishes_analysis_before_starting_compilers(self) -> None:
        native = {
            "GITHUB_ACTIONS": "true",
            "RUNNER_ENVIRONMENT": "self-hosted",
            "RUNNER_OS": "Linux",
        }
        limits = {
            "--loading_phase_threads=2",
            "--experimental_skymeld_analysis_overlap_percentage=0",
        }
        for command in ("build", "test", "run", "coverage", "query", "info"):
            with self.subTest(command=command):
                args = [command, "--", "//codex-rs/cli:codex"]
                configured = run_bazel_with_buildbuddy.bazel_args_with_remote_config(
                    args, native
                )
                expected = set() if command in {"query", "info"} else limits
                self.assertEqual(limits.intersection(configured), expected)
        for change in (
            {"RUNNER_ENVIRONMENT": "github-hosted"},
            {"RUNNER_OS": "macOS"},
            {"GITHUB_ACTIONS": "false"},
            {"BUILDBUDDY_API_KEY": "test-key"},
        ):
            with self.subTest(change=change):
                configured = run_bazel_with_buildbuddy.bazel_args_with_remote_config(
                    ["build", "--", "//codex-rs/cli:codex"], native | change
                )
                self.assertFalse(limits.intersection(configured))

    def test_persistent_runner_uses_cache_and_keeps_explicit_job_limit(self) -> None:
        env = {
            "GITHUB_ACTIONS": "true",
            "RUNNER_ENVIRONMENT": "self-hosted",
            "CODEX_BAZEL_JOBS": "12",
            "CODEX_BAZEL_TEST_JOBS": "2",
            "BAZEL_DISK_CACHE": "/cache/actions",
        }
        args = ["test", "--config=ci-bazel", "--jobs=6", "--", "//codex-rs/cli:all"]
        self.assertEqual(
            run_bazel_with_buildbuddy.bazel_args_with_remote_config(args, env),
            [
                "test",
                "--config=ci-local",
                "--jobs=12",
                "--local_test_jobs=2",
                "--config=ci-bazel",
                "--jobs=6",
                "--disk_cache=/cache/actions",
                "--experimental_disk_cache_gc_max_size=32G",
                "--experimental_disk_cache_gc_idle_delay=1s",
                "--",
                "//codex-rs/cli:all",
            ],
        )
        env["RUNNER_ENVIRONMENT"] = "github-hosted"
        del env["BAZEL_DISK_CACHE"]
        self.assertEqual(
            run_bazel_with_buildbuddy.bazel_args_with_remote_config(args, env),
            ["test", "--config=ci-local", *args[1:]],
        )

    def test_shared_runner_cache_avoids_duplicate_local_artifacts(self) -> None:
        env = {
            "GITHUB_ACTIONS": "true",
            "RUNNER_ENVIRONMENT": "self-hosted",
            "IDLE_CI_REMOTE_CACHE": "http://10.0.2.2:18500",
            "BAZEL_DISK_CACHE": "/cache/actions",
        }
        args = ["test", "--", "//codex-rs/cli:all"]
        configured = run_bazel_with_buildbuddy.bazel_args_with_remote_config(args, env)
        self.assertIn("--disk_cache=", configured)
        self.assertNotIn("--disk_cache=/cache/actions", configured)
        self.assertLess(configured.index("--disk_cache="), configured.index("--"))

        explicit = ["test", "--disk_cache=/custom", *args[1:]]
        configured = run_bazel_with_buildbuddy.bazel_args_with_remote_config(
            explicit, env
        )
        self.assertIn("--disk_cache=/custom", configured)
        self.assertNotIn("--disk_cache=", configured)

        query = run_bazel_with_buildbuddy.bazel_args_with_remote_config(
            ["query", "--", "//codex-rs/cli:all"], env
        )
        self.assertFalse(any(arg.startswith("--disk_cache=") for arg in query))

    def test_persistent_runner_rejects_invalid_job_limit(self) -> None:
        for value in ("0", "-1", "unlimited"):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "positive integer"),
            ):
                run_bazel_with_buildbuddy.bazel_args_with_remote_config(
                    ["test", "//codex-rs/cli:all"],
                    {
                        "GITHUB_ACTIONS": "true",
                        "RUNNER_ENVIRONMENT": "self-hosted",
                        "CODEX_BAZEL_JOBS": value,
                    },
                )

    def test_persistent_runner_module_and_query_commands_keep_repository_caches(
        self,
    ) -> None:
        env = {
            "GITHUB_ACTIONS": "true",
            "RUNNER_ENVIRONMENT": "self-hosted",
            "CODEX_BAZEL_JOBS": "12",
            "CODEX_BAZEL_TEST_JOBS": "2",
            "BAZEL_DISK_CACHE": "/cache/actions",
            "BAZEL_REPOSITORY_CACHE": "/cache/downloads",
            "BAZEL_REPO_CONTENTS_CACHE": "/cache/repositories",
        }
        for args in (
            ["mod", "deps", "--lockfile_mode=error"],
            ["query", "--", "//codex-rs/utils/absolute-path:all"],
        ):
            with self.subTest(command=args[0]):
                separator = args.index("--") if "--" in args else len(args)
                self.assertEqual(
                    run_bazel_with_buildbuddy.bazel_args_with_remote_config(args, env),
                    [
                        args[0],
                        "--config=ci-local",
                        *args[1:separator],
                        "--repo_contents_cache=/cache/repositories",
                        "--repository_cache=/cache/downloads",
                        *args[separator:],
                    ],
                )

    def test_upstream_push_selects_openai_rbe_before_target_separator(self) -> None:
        with TemporaryDirectory() as temp_dir:
            env = self.github_env(temp_dir, event_name="push")

            self.assertEqual(
                run_bazel_with_buildbuddy.bazel_args_with_remote_config(
                    ["build", "--config=ci-linux", "--", "//codex-rs/cli:codex"],
                    env,
                ),
                [
                    "build",
                    "--config=buildbuddy-openai-rbe",
                    "--remote_header=x-buildbuddy-api-key=token",
                    "--config=ci-linux",
                    "--",
                    "//codex-rs/cli:codex",
                ],
            )

    def test_windows_cross_ci_configuration_follows_remote_configuration(self) -> None:
        env = {"BUILDBUDDY_API_KEY": "fork-token"}

        self.assertEqual(
            run_bazel_with_buildbuddy.bazel_args_with_remote_config(
                ["build", "--config=ci-windows-cross", "//codex-rs/cli:codex"],
                env,
            ),
            [
                "build",
                "--config=buildbuddy-generic-rbe",
                "--remote_header=x-buildbuddy-api-key=fork-token",
                "--config=ci-windows-cross",
                "//codex-rs/cli:codex",
            ],
        )

    def test_query_remote_configuration_is_inserted_before_expression(self) -> None:
        expression = 'kind("rust_library rule", //codex-rs/...)'
        env = {"BUILDBUDDY_API_KEY": "fork-token"}

        for command in ("query", "cquery", "aquery"):
            with self.subTest(command=command):
                self.assertEqual(
                    run_bazel_with_buildbuddy.bazel_args_with_remote_config(
                        [
                            command,
                            "--config=ci-windows-cross",
                            "--output=label",
                            expression,
                        ],
                        env,
                    ),
                    [
                        command,
                        "--config=buildbuddy-generic-rbe",
                        "--remote_header=x-buildbuddy-api-key=fork-token",
                        "--config=ci-windows-cross",
                        "--output=label",
                        expression,
                    ],
                )

    def test_same_repository_pull_request_selects_openai_host(self) -> None:
        with TemporaryDirectory() as temp_dir:
            self.assertEqual(
                run_bazel_with_buildbuddy.remote_config(
                    ["build", "--config=ci-v8"], self.github_env(temp_dir)
                ),
                "buildbuddy-openai-rbe",
            )

    def test_fork_pull_request_cannot_select_openai_host(self) -> None:
        with TemporaryDirectory() as temp_dir:
            env = self.github_env(temp_dir, fork=True)

            self.assertEqual(
                run_bazel_with_buildbuddy.remote_config(
                    ["build", "--config=ci-v8"], env
                ),
                "buildbuddy-generic-rbe",
            )

    def test_run_in_fork_repository_cannot_select_openai_host(self) -> None:
        with TemporaryDirectory() as temp_dir:
            env = self.github_env(temp_dir, repository="contributor/codex")

            self.assertEqual(
                run_bazel_with_buildbuddy.remote_config(
                    ["build", "--config=ci-v8"], env
                ),
                "buildbuddy-generic-rbe",
            )

    def test_pull_request_without_readable_event_payload_fails_closed(self) -> None:
        for event_path in (None, "missing-event.json"):
            env = {
                "BUILDBUDDY_API_KEY": "token",
                "GITHUB_ACTIONS": "true",
                "GITHUB_EVENT_NAME": "pull_request",
                "GITHUB_REPOSITORY": "openai/codex",
            }
            if event_path is not None:
                env["GITHUB_EVENT_PATH"] = event_path

            with self.subTest(event_path=event_path):
                self.assertEqual(
                    run_bazel_with_buildbuddy.remote_config(["build"], env),
                    "buildbuddy-generic",
                )

    def test_bazel_command_uses_configured_binary_locally(self) -> None:
        self.assertEqual(
            run_bazel_with_buildbuddy.bazel_command(
                "info",
                "execution_root",
                env={"CODEX_BAZEL_BIN": "fake-bazel"},
            ),
            ["fake-bazel", "info", "execution_root"],
        )

    def test_native_linux_bounds_bazel_server_without_overriding_limits(self) -> None:
        env = {
            "GITHUB_ACTIONS": "true",
            "RUNNER_ENVIRONMENT": "self-hosted",
            "RUNNER_OS": "Linux",
        }
        cpu = "--host_jvm_args=-XX:ActiveProcessorCount=4"
        heap = "--host_jvm_args=-Xmx1536m"
        carriers = "--host_jvm_args=-Djdk.virtualThreadScheduler.maxPoolSize=16"
        defaults = run_bazel_with_buildbuddy.startup_args(["query"], env)
        self.assertIn(cpu, defaults)
        self.assertIn(heap, defaults)
        self.assertIn(carriers, defaults)
        with (
            mock.patch.object(
                os, "sched_getaffinity", return_value={1, 4, 8, 9, 12}, create=True
            ),
            mock.patch.object(os, "getpid", return_value=4),
            mock.patch.object(os, "sched_setaffinity", create=True) as restrict,
        ):
            run_bazel_with_buildbuddy.limit_native_cpus(env)
            restrict.assert_called_once_with(0, [12, 1, 4, 8])
        explicit = run_bazel_with_buildbuddy.startup_args(
            [
                "--host_jvm_args=-XX:ActiveProcessorCount=2",
                "--host_jvm_args=-Djdk.virtualThreadScheduler.maxPoolSize=8",
                "--host_jvm_args=-Xmx1g",
                "test",
            ],
            env,
        )
        self.assertNotIn(cpu, explicit)
        self.assertNotIn(heap, explicit)
        self.assertNotIn(carriers, explicit)
        for other in (
            {"RUNNER_ENVIRONMENT": "github-hosted"},
            {"RUNNER_OS": "macOS"},
            {"GITHUB_ACTIONS": "false"},
        ):
            limits = run_bazel_with_buildbuddy.startup_args(["test"], env | other)
            self.assertNotIn(cpu, limits)
            self.assertNotIn(heap, limits)
            self.assertNotIn(carriers, limits)

    def test_bazel_command_normalizes_github_actions_startup_options(self) -> None:
        env = {
            "BAZEL_OUTPUT_USER_ROOT": "/tmp/bazel-output",
            "GITHUB_ACTIONS": "true",
        }

        self.assertEqual(
            run_bazel_with_buildbuddy.bazel_command("build", "//codex-rs/...", env=env),
            [
                "bazel",
                "--output_user_root=/tmp/bazel-output",
                "--noexperimental_remote_repo_contents_cache",
                "build",
                "--config=ci-local",
                "//codex-rs/...",
            ],
        )
        self.assertEqual(
            run_bazel_with_buildbuddy.bazel_command(
                "--experimental_remote_repo_contents_cache",
                "build",
                "//codex-rs/...",
                env=env,
            ),
            [
                "bazel",
                "--output_user_root=/tmp/bazel-output",
                "--experimental_remote_repo_contents_cache",
                "build",
                "--config=ci-local",
                "//codex-rs/...",
            ],
        )

    def test_bazel_command_uses_configured_local_caches(self) -> None:
        env = {
            "BAZEL_REPO_CONTENTS_CACHE": "/tmp/bazel-repo-contents",
            "BAZEL_REPOSITORY_CACHE": "/tmp/bazel-repository",
        }

        self.assertEqual(
            run_bazel_with_buildbuddy.bazel_command(
                "build",
                "--config=local",
                "//codex-rs/...",
                env=env,
            ),
            [
                "bazel",
                "build",
                "--config=local",
                "//codex-rs/...",
                "--repo_contents_cache=/tmp/bazel-repo-contents",
                "--repository_cache=/tmp/bazel-repository",
            ],
        )

    def test_bazel_command_adds_local_caches_before_separator(self) -> None:
        self.assertEqual(
            run_bazel_with_buildbuddy.bazel_command(
                "build",
                "//codex-rs/...",
                "--",
                "--program-arg",
                env={"BAZEL_REPOSITORY_CACHE": "/tmp/bazel-repository"},
            ),
            [
                "bazel",
                "build",
                "//codex-rs/...",
                "--repository_cache=/tmp/bazel-repository",
                "--",
                "--program-arg",
            ],
        )

    def test_main_preserves_spaced_argument_and_child_exit_status(self) -> None:
        spaced_arg = (
            r"--test_env=PATH=C:\Program Files\PowerShell\7;C:\Program Files\Git\bin"
        )
        child_code = (
            f"import sys; sys.exit(37 if sys.argv[1] == {spaced_arg!r} else 91)"
        )
        env = os.environ.copy()
        env["CODEX_BAZEL_BIN"] = sys.executable
        env.pop("BAZEL_OUTPUT_USER_ROOT", None)
        env.pop("BUILDBUDDY_API_KEY", None)
        env.pop("GITHUB_ACTIONS", None)

        result = subprocess.run(
            [
                sys.executable,
                str(Path(run_bazel_with_buildbuddy.__file__)),
                "-c",
                child_code,
                spaced_arg,
            ],
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )

        self.assertEqual(result.returncode, 37, result.stderr)


if __name__ == "__main__":
    unittest.main()
