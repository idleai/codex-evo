#!/usr/bin/env python3
"""Guard the fork's Linux CI boundary during upstream imports."""

from pathlib import Path
import re
import tomllib


ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
DALEK_ADVISORY = "RUSTSEC-2026-0620"
RETIRED = {
    "v8-canary.yml",
    "rusty-v8-release.yml",
    "rust-ci.yml",
    "rust-ci-full.yml",
    "rust-ci-full-nextest-platform.yml",
    "postmerge-ci.yml",
    "rust-release-windows.yml",
    "rust-release-provisioned-macos.yml",
    "rust-release-argument-comment-lint.yml",
}


def ubuntu_runner_fields(text):
    fields = re.finditer(
        r"(?m)^(?P<indent> *)runs-on:[^\n]*(?:\n(?P=indent) [^\n]*)*", text
    )
    return [
        field.group().strip()
        for field in fields
        if re.search(r"\bubuntu-[\w.-]+", field.group(), re.I)
    ]


def reviewed_dalek_build(versions, cargo_channel, bazel_module):
    release = r"[0-9]+\.[0-9]+\.[0-9]+"
    if "4.1.3" not in versions or not re.fullmatch(release, cargo_channel):
        return False
    for version in versions - {"4.1.3"}:
        if not re.fullmatch(release, version):
            return False
        if tuple(map(int, version.split("."))) < (5, 1, 0):
            return False
    defaults = re.findall(
        r"^toolchains\.toolchain\((.*?)^\)", bazel_module, re.M | re.S
    )
    return len(defaults) == 1 and bool(
        re.search(rf'^ *version *= *"{release}",? *$', defaults[0], re.M)
    )


def dalek_policy_errors(root):
    workspace = root / "codex-rs"
    ignored = set()
    for path in (workspace / "deny.toml", workspace / ".cargo/audit.toml"):
        entries = tomllib.loads(path.read_text())["advisories"].get("ignore", [])
        ignored.update(
            item.get("id") if isinstance(item, dict) else item for item in entries
        )
    if DALEK_ADVISORY not in ignored:
        return []
    packages = tomllib.loads((workspace / "Cargo.lock").read_text())["package"]
    versions = {pkg["version"] for pkg in packages if pkg["name"] == "curve25519-dalek"}
    toolchain = tomllib.loads((workspace / "rust-toolchain.toml").read_text())[
        "toolchain"
    ]
    bazel_module = (root / "MODULE.bazel").read_text()
    if reviewed_dalek_build(versions, toolchain["channel"], bazel_module):
        return []
    return [
        f"{DALEK_ADVISORY}: remove or reassess the 4.1.3 exception; it requires "
        "pinned stable Cargo and Bazel release toolchains and all other Dalek versions >=5.1.0."
    ]


def main():
    failures = dalek_policy_errors(ROOT)
    for path in WORKFLOWS.glob("*.y*ml"):
        if path.name in RETIRED:
            failures.append(f"{path.name}: retired upstream workflow restored")
        text = path.read_text()
        for field in ubuntu_runner_fields(text):
            failures.append(
                f"{path.name}: use the configured Linux runner, not {field}"
            )
        for line in text.splitlines():
            if re.search(r"(?:runs-on|runner|os):.*(?:macos|windows)", line, re.I):
                failures.append(f"{path.name}: non-Linux runner: {line.strip()}")
        if re.search(r"--config[= ]ci-v8|v8_from_source[= ]true", text):
            failures.append(f"{path.name}: V8 source build restored")
        for reference in re.findall(r"uses: \./\.github/workflows/(\S+)", text):
            if not (WORKFLOWS / reference).is_file():
                failures.append(f"{path.name}: missing reusable workflow {reference}")
    if failures:
        raise SystemExit("\n".join(failures))
    print("Idle Linux workflow policy passed.")


if __name__ == "__main__":
    main()
