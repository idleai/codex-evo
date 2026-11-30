"""Route read-only Linux CI to the homogeneous idle-ci pool. Never relabel runners."""

import argparse
import json
import subprocess
from pathlib import Path

POOL = "idle-ci"
HOSTED = "ubuntu-24.04"
REPOSITORIES = (
    "app-core",
    "codex-evo",
    "editchain",
    "host-tools",
    "memos",
    "offstage",
    "vscode-extension",
    "web-ui",
)


def repository_routes(repository):
    if repository not in REPOSITORIES:
        raise ValueError(f"Not a reviewed CI repository: {repository}")
    routes = {
        "IDLE_LINUX_RUNNER": POOL,
        "IDLE_HOSTED_LINUX_RUNNER": HOSTED,
        "IDLE_BACKGROUND_RUNNER": POOL if repository == "offstage" else HOSTED,
    }
    if repository == "codex-evo":
        routes["CODEX_LINUX_RUNNER"] = HOSTED
    return routes


def read_routes(slug, names):
    selected = dict.fromkeys(names)
    page = 1
    while True:
        rows = json.loads(
            subprocess.check_output(
                [
                    "gh",
                    "api",
                    f"repos/{slug}/actions/variables?per_page=100&page={page}",
                ],
                text=True,
            )
        )["variables"]
        selected.update(
            {row["name"]: row["value"] for row in rows if row["name"] in selected}
        )
        if len(rows) < 100:
            return selected
        page += 1


def configure(organization, repositories, record_directory=None):
    desired = {repo: repository_routes(repo) for repo in repositories}
    before = {
        repo: read_routes(f"{organization}/{repo}", routes)
        for repo, routes in desired.items()
    }
    changes = [
        (repo, name, value)
        for repo, routes in desired.items()
        for name, value in routes.items()
        if before[repo][name] != value
    ]
    print(json.dumps({"desired": desired, "changes": changes}, indent=2))
    if record_directory is None or not changes:
        return
    record_directory.mkdir(parents=True, exist_ok=True)
    with (record_directory / "variables-before.json").open("x") as snapshot:
        json.dump(before, snapshot, indent=2)
        snapshot.write("\n")
    for repo, name, value in changes:
        subprocess.run(
            [
                "gh",
                "variable",
                "set",
                name,
                "--repo",
                f"{organization}/{repo}",
                "--body",
                value,
            ],
            check=True,
        )
    for repo, routes in desired.items():
        if read_routes(f"{organization}/{repo}", routes) != routes:
            raise RuntimeError(f"Route readback did not match for {repo}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--organization", default="idleai")
    parser.add_argument("--repo", action="append", choices=REPOSITORIES)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--record-directory", type=Path)
    args = parser.parse_args()
    if args.apply and args.record_directory is None:
        parser.error("--apply requires a fresh --record-directory for rollback")
    configure(
        args.organization,
        args.repo or REPOSITORIES,
        args.record_directory if args.apply else None,
    )


if __name__ == "__main__":
    main()
