# Idle CI

This directory owns the fork's CI policy. Preserve it during upstream imports.
Do not restore upstream workflow matrices without an explicit policy change.

Pull requests run hosted preflight checks before allocating one Linux GNU Bazel
job. That job tests changed Rust packages and the core Idle runtime, app server,
daemon, authorization and Linux sandbox packages, and compiles the shipped CLI,
app server and execution server. SDK checks run when SDK files change.
Documentation-only changes do not allocate a Rust runner. `CI required` fails for failed, cancelled or
unexpectedly skipped jobs.

Five-minute builds and ten-minute total PR feedback are performance targets,
not merge requirements. The terminal job reports elapsed time without failing
slow attempts. Workflows do not set explicit job timeouts.

The eight native services on `idle-ci` share the VM's CPUs at equal weight. No
service has a CPU quota or a dedicated core set: one busy slot can use the whole
pool's 96 CPU equivalents, and Linux redistributes time as other slots get busy.
On a freshly provisioned `idle-ci` guest, install the native runner drop-in
without restarting or re-registering the runners:

```bash
sudo install -D -m 0644 scripts/ci-runner/native-slot-resources.conf \
  /etc/systemd/system/idle-ci-runner@.service.d/50-resource-budget.conf
sudo systemctl daemon-reload
for slot in {01..08}; do
  unit="idle-ci-runner@$slot.service"
  if systemctl is-active --quiet "$unit"; then
    sudo systemctl set-property --runtime "$unit" CPUWeight=100 CPUQuota= AllowedCPUs= MemoryHigh=8G MemoryMax=12G
  fi
done
```

Memory is not reserved per slot. Each service starts reclaiming at 8 GiB and
has a 12 GiB hard limit. All eight together still start reclaiming at 48 GiB
and **cannot exceed 52 GiB**; eight simultaneous jobs are not guaranteed 12 GiB
each. Swap stays disabled and threads count toward the 512-task limit. A child
OOM can fail its job without systemd stopping the whole runner service.

Local Bazel builds finish analysis with two loading threads before launching up
to two compile actions. The Linux test step runs one Bazel action at a time:
even a single unoptimized Rust protocol test compile and its Bazel server
exceeded the previous 6 GiB cap. Each Rust test binary uses four test threads.
Both the scoped and full TypeScript SDK suites use two Jest workers. SDK tests
give each CLI subprocess two Tokio workers instead of sizing its thread pool
for the entire VM. These are tool settings, not CPU reservations.

Pushes to `idle-base` and `main`, a daily scheduled run, and manual full runs
validate the broader Linux Rust suite. New revisions replace older runs for the
same branch or PR. Read-only Linux Bazel and SDK branch validation uses the
same pool as internal PRs. Hosted preflight and the Docker SDK check stay hosted.

All Codex build workflows use Linux. Dedicated V8/Code Mode tests, V8 source
builds, and macOS/Windows jobs are excluded, including release and manual paths.
Required Linux binaries still use the existing pinned prebuilt V8 archive.
Application code and platform implementations are outside this policy change.

`IDLE_LINUX_RUNNER=idle-ci` selects any of the eight Debian `Default` slots for
same-repository PRs and branch pushes, schedules and manual CI. Busy slots queue;
there is no automatic hosted overflow. `IDLE_HOSTED_LINUX_RUNNER` selects the
GitHub-hosted image for forks, tags, preflight, Docker, and privileged jobs.
Configure the hosted selector before merging a workflow that uses it; do not set
it to a self-hosted label. The native Bazel/SDK checks do not request the Bazel
secret environment or pass BuildBuddy keys. Older refs still use the legacy
`CODEX_LINUX_RUNNER` and `IDLE_BACKGROUND_RUNNER` selectors.

Release tags build Linux GNU packages with Bazel and publish them on GitHub
after full CI and checksum verification. Fork releases use `codex-evo-v<version>`;
`rust-v<version>` tags remain supported. The tagged commit must declare the same
version in `codex-rs/Cargo.toml`. Alpha and beta versions publish as prereleases.
Use a separate release commit to keep the development branch at `0.0.0`.
Existing published assets remain available. Publishing npm/Python or
other platform packages requires a separate, explicitly configured release path.

The repository's `CI required` ruleset is staged for activation after this policy
lands on `idle-base`. It accepts only the GitHub Actions check of that name.
