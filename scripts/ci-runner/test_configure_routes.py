import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from configure_routes import (
    HOSTED,
    POOL,
    REPOSITORIES,
    configure,
    read_routes,
    repository_routes,
)


class RoutingTests(unittest.TestCase):
    def test_one_ci_label_without_privileged_or_legacy_consumers(self):
        for repository in REPOSITORIES:
            routes = repository_routes(repository)
            self.assertEqual(routes["IDLE_LINUX_RUNNER"], POOL)
            self.assertEqual(routes["IDLE_HOSTED_LINUX_RUNNER"], HOSTED)
            self.assertEqual(
                routes["IDLE_BACKGROUND_RUNNER"],
                POOL if repository == "offstage" else HOSTED,
            )
        self.assertEqual(repository_routes("codex-evo")["CODEX_LINUX_RUNNER"], HOSTED)
        with self.assertRaises(ValueError):
            repository_routes("unreviewed")

    def test_read_only_named_variables_across_pages(self):
        pages = [
            {
                "variables": [
                    {"name": str(index), "value": "unrelated"} for index in range(100)
                ]
            },
            {"variables": [{"name": "IDLE_LINUX_RUNNER", "value": POOL}]},
        ]
        with patch(
            "configure_routes.subprocess.check_output",
            side_effect=map(json.dumps, pages),
        ):
            result = read_routes("idleai/memos", repository_routes("memos"))
        self.assertEqual(
            result,
            {
                "IDLE_LINUX_RUNNER": POOL,
                "IDLE_HOSTED_LINUX_RUNNER": None,
                "IDLE_BACKGROUND_RUNNER": None,
            },
        )

    def test_preview_apply_readback_and_repeat(self):
        after = repository_routes("memos")
        before = dict(after, IDLE_HOSTED_LINUX_RUNNER=None)
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(StringIO()):
            directory = Path(temp)
            with (
                patch(
                    "configure_routes.read_routes",
                    side_effect=[before, before, after, after],
                ),
                patch("configure_routes.subprocess.run") as write,
            ):
                configure("idleai", ["memos"])
                write.assert_not_called()
                configure("idleai", ["memos"], directory)
                self.assertEqual(
                    json.loads((directory / "variables-before.json").read_text()),
                    {"memos": before},
                )
                configure("idleai", ["memos"], directory)
                write.assert_called_once_with(
                    [
                        "gh",
                        "variable",
                        "set",
                        "IDLE_HOSTED_LINUX_RUNNER",
                        "--repo",
                        "idleai/memos",
                        "--body",
                        HOSTED,
                    ],
                    check=True,
                )

    def test_never_overwrite_rollback_snapshot(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(StringIO()):
            directory = Path(temp)
            (directory / "variables-before.json").touch()
            with (
                patch(
                    "configure_routes.read_routes",
                    return_value=dict.fromkeys(repository_routes("offstage")),
                ),
                patch("configure_routes.subprocess.run") as write,
            ):
                with self.assertRaises(FileExistsError):
                    configure("idleai", ["offstage"], directory)
                write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
