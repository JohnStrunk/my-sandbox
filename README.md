# my-sandbox

A secure, VM-native development environment for AI-assisted coding and modern
software projects. `devbox` enters one shared Fedora Lima VM at the current
project directory; OpenCode and the VM's development toolchain run inside it.
Docker CE runs as the rootful system daemon inside the guest and the Docker
CLI uses `/var/run/docker.sock` by default. Podman remains a separate rootless
runtime for explicitly selected workflows, with its own socket and storage.
Kind has separate Docker CE and Podman providers; the validation commands
require the provider to be selected.

The VM template, host requirements, mounts, provisioning, and lifecycle details
are documented in [`lima/README.md`](lima/README.md).

With the current manifest's `consumers.lima: false` flags for `docker_ce`,
`containerd_io`, and `docker_buildx_plugin`, fresh and recreated VMs request the
unversioned DNF5 package names `docker-ce`, `docker-ce-cli`, `containerd.io`,
and `docker-buildx-plugin` from Docker's signature-checked Fedora stable
repository; DNF selects the latest compatible set. The stored manifest
versions are not current install pins. This is an intentional
stable/recreate-only cadence: complete sets are not refreshed on ordinary
restarts, so long-lived VMs may lag Fedora stable until `devbox --recreate`.

If a set is absent or partial, boot provisioning retries all four names. DNF5
does not upgrade already-installed named packages, so missing components may be
installed from current metadata while installed siblings stay as-is; partial
repair does not guarantee a coherent newest set. Recreate for a coherent
newest compatible set. Fedora stable metadata is mutable, and newest EVRs may
differ by architecture. See the Lima guide for details.

## Start and manage the VM

After completing the one-time host setup in the Lima guide, run the launcher
from a project under `~/src`:

```shell
cd ~/src/my-project
devbox                 # open a shell at this project path in the VM
devbox opencode        # start OpenCode in this project
devbox --debug opencode # enable debug logs for all managed-service sessions
devbox --no-debug opencode # disable managed-service debug logs
devbox --stop          # gracefully stop the shared VM
devbox --recreate      # create a fresh VM, then open its interactive shell
devbox --recreate -- true # non-interactive recreation
devbox --recreate -- git status   # run a command in the fresh VM
devbox -r -- opencode            # short form; run a command after recreation
devbox --stop && devbox -- git status # reapply manifest/tool updates, then run a command
devbox --delete        # remove the VM without starting or recreating it
```

The first invocation creates the VM from this checkout's Lima template. The
launcher starts it on demand, maps the current project path into the guest, and
rejects paths outside configured mounts. `--recreate` validates that mapping
before deleting the configured VM, then creates and starts a fresh VM from this
checkout's Lima template. An optional command runs only after readiness checks
pass, in the mapped current directory, with the normal filtered environment;
its argv and exit status are preserved. Bare `devbox --recreate` opens the
normal interactive shell in the fresh VM; use `devbox --recreate -- true` for
non-interactive automation. Use `--` before a command that starts with an
option.

`devbox --recreate` loses VM-local state but preserves host-mounted projects,
configuration, and OpenCode L1 state. If the VM does not exist, recreation just
creates it. `devbox --delete` removes the configured Lima instance and its
guest-local state without starting or recreating it; this explicitly removes
Lima's protection before deletion. Host-mounted files remain intact. See the
Lima guide for details and VM recreation requirements.

## Worktrees and Python environments

Use the normal Git worktree workflow, with commands run inside the VM. Give
each worktree its own VM-local Python environment; the checkout itself is on a
host-shared mount, so a single `.venv` must not be used by both host and guest.

```shell
cd ~/src/my-project
git worktree add .worktrees/my-change origin/main
cd .worktrees/my-change
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/my-project-my-change"
uv sync --extra test
```

Keep the worktree in `~/src`, use it from either the host or the VM (not both),
and do not store virtual environments or tool caches on the shared project
mount. Repository-specific agent instructions are in [`AGENTS.md`](AGENTS.md).

## VM toolchain and agent integrations

The manifest in [`lima/tool-versions.json`](lima/tool-versions.json) pins
OpenCode, CodeRabbit CLI, Go, Rust, Ruby, Node.js, Python/uv, Playwright,
ast-grep, Semble, Repomix, cloud and productivity CLIs, linters, and release
inspection utilities. Separately, the VM includes Fedora's distro-provided
C/C++ toolchain: GCC/G++, GNU Make, CMake, GDB, Ninja, and pkg-config. These
package versions follow Fedora rather than the manifest. The additional C/C++
development packages are VM-only; see the [Lima guide](lima/README.md) for the
Fedora package names and recreation requirements. The VM also includes kind,
Minikube v1.39.0, kubectl, Krew v0.5.0 in the guest-user `~/.krew` plugin
store, Helm, and Pipenv. `devbox-toolchain-check` verifies manifest-pinned
versions and reports the installed C/C++ tools; `--tool <name>` checks one
tool by manifest or hyphenated name, and `--json` prints machine-readable
records. `devbox-go --doctor` shows a Go project's selected toolchain.

The VM-owned agent capability catalog is staged at
`~/.agents/skills/devbox-tools/SKILL.md` inside the guest. A local Miro
guidance skill is staged at `~/.agents/skills/miro/SKILL.md`. A fresh
session on a new or recreated VM discovers it automatically. The skill
documents board-URL, read-only, write-safety, and frame-scoping rules for
Miro MCP work. See the
[Miro MCP guide](lima/README.md#miro-mcp-with-oauth). Immediately before
launch, the VM generates an in-memory OpenCode overlay with baseline
permissions, an always-on Miro MCP server, and the optional credential-gated
integrations. It does not generate provider or model settings. EnMaaS and
Models.corp provider and model settings are user-managed in
`~/.config/opencode/opencode.jsonc`. Credential values are never serialized
into the runtime overlay.

| Integration | Enablement |
| --- | --- |
| GitHub | Authenticated `gh` CLI; it is the canonical GitHub interface. |
| CodeRabbit CLI | `coderabbit`/`cr` local reviews; host `~/.coderabbit` config is available only in the trusted L1. |
| Semble | Local CLI/MCP and a VM-local model/index cache. |
| Miro | Always enabled. Uses OAuth with a one-time in-VM `opencode mcp auth miro` sign-in. After authentication, every session loads the Miro tool definitions, and the granted token can write to and delete board items. OpenCode stores the token in the host-readable OpenCode database, and the OpenCode database persists across VM restarts. See the [Miro MCP guide](lima/README.md#miro-mcp-with-oauth). |
| Context7 | `CONTEXT7_API_KEY`. |
| Tavily search | `TAVILY_API_KEY`, through OpenCode's built-in web search. |
| The Source | `IGLOO_MCP_*` credentials; VM trusts the internal CA roots. |
| EnMaaS | A complete `ENMAAS_URL`/`ENMAAS_API_KEY` pair is forwarded; full URL validation runs on the `devbox opencode` launch path. Provider and model settings are user-managed in OpenCode config. The pair is also used by the opt-in OpenAI-compatible inference test. |
| Models.corp | A complete, non-empty `MODELSCORP_URL`/`MODELSCORP_API_KEY` pair is forwarded only when both are non-empty; `MODELSCORP_URL` must use HTTPS. Provider/model settings and full URL validation remain user-managed in OpenCode config. |
| EnMaaS model listing | `list-models.sh` requires `ENMAAS_URL` and `ENMAAS_API_KEY`. It requests `/models` using both the Anthropic-compatible (`x-api-key` and `anthropic-version`) and OpenAI-compatible (`Authorization: Bearer`) formats, since the available model sets can differ. |

Devbox forwards EnMaaS only as a non-empty pair. The host rejects non-HTTPS
schemes, and the guest validates the full URL on the `devbox opencode` launch
path. With a complete pair, direct OpenAI/Anthropic keys and the direct
Anthropic base URL are removed from the guest environment. Devbox does not
generate provider or model settings; manage those in your user OpenCode config
(see the [Lima guide](lima/README.md) for the expected provider settings). A
provider configured with `env: []` and EnMaaS references does not fall back to
ordinary provider credentials when the pair is absent. OpenCode project-level
settings can override the global provider endpoint, so only forward EnMaaS
credentials to trusted projects.

Devbox forwards a complete `MODELSCORP_URL`/`MODELSCORP_API_KEY` pair only when
both are non-empty; it requires an HTTPS scheme. It does not fully parse or
validate `MODELSCORP_URL`; full endpoint validation is left to the user-managed
OpenCode configuration. Models.corp is additive and leaves EnMaaS behavior
unchanged: unlike a complete EnMaaS pair, it does not itself unset
`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, or `ANTHROPIC_BASE_URL`.

The launcher passes a strict allowlist of supported provider credentials. The
VM mounts only selected project, knowledge-base, and configuration paths; see
the [mount table](lima/README.md#shared-vs-vm-local-state) for details.

## Security posture

- The Lima VM is the only devbox runtime. Its template mounts only explicit
  project, knowledge-base, and selected configuration directories; it never
  mounts all of `$HOME`.
- Require Lima **2.1.3 or newer** for the guest-agent security fix. Keep the
  host kernel patched and reboot promptly when updates require it.
- Nested virtualization is enabled for L2 test VMs and related project tools.
  This is an accepted residual risk; mitigate it with host kernel patch
  discipline and restrict `/dev/kvm` to the `root:kvm` group (mode `0660`). Add
  the host user to `kvm`; do not make the device world-writable.
- Host configuration and credentials are mounted behind a protected parent,
  and provider environment variables cross into the VM only through the
  launcher's explicit allowlist.
- Docker group and socket access are guest-root-equivalent: the daemon can
  access and modify data available through VM mounts. This does not grant
  host-root access; Docker remains inside the Lima guest.
- When EnMaaS credentials are forwarded, project OpenCode config can override
  `providers.*.settings.baseURL` while `{env:ENMAAS_API_KEY}` remains available;
  Models.corp config can similarly override provider endpoints while
  `MODELSCORP_API_KEY` remains available. Only use forwarded EnMaaS or
  Models.corp credentials with trusted projects.

## Testing

Install test dependencies in the VM-local environment for the active worktree:

```shell
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/my-sandbox-my-change"
uv sync --extra test
```

Run tests through the sanitized wrapper. It creates a temporary `HOME` and XDG
tree, drops host credentials/config overrides, and forwards only the small
non-secret environment required by the selected tier.

In local `--guest-vm` mode, same-UID test processes can still read host-mounted
files under `~/.host-config` (including CLI credentials). Use this mode only
with trusted source. CI runs tests in a fresh guest with empty config and
credential mounts.

```shell
# Fast lint and unit-test iteration
./scripts/sanitized-test.sh --guest-vm --vm-lock -- \
  env UV_PROJECT_ENVIRONMENT="$UV_PROJECT_ENVIRONMENT" \
  PRE_COMMIT_HOME="$HOME/.cache/pre-commit" ./scripts/fast-check.sh

# Tests against this provisioned VM, including the kind smoke test
./scripts/sanitized-test.sh --guest-vm --vm-lock --require-vm -- \
  env UV_PROJECT_ENVIRONMENT="$UV_PROJECT_ENVIRONMENT" \
  uv run --extra test pytest -m "vm or e2e_kind"

# Lima-in-Lima coverage (requires host nested KVM)
./scripts/sanitized-test.sh --guest-vm --vm-lock --require-recursive-vm -- \
  env UV_PROJECT_ENVIRONMENT="$UV_PROJECT_ENVIRONMENT" \
  uv run --extra test pytest -m recursive

# Fedora 44 package/tool preflight (no KVM required)
./scripts/fedora-preflight.sh
```

The Fedora container preflight installs the shared non-VM package set, the
manifest-pinned Ruby RPM, and representative manifest-pinned release tools. It
uses BuildKit layer caching for repeated local builds; CI uses the GitHub
Actions BuildKit cache. The image entry point always refreshes DNF metadata and
re-resolves package pins, so cached tool layers cannot hide a package that has
left the repositories. Set `FEDORA_PREFLIGHT_IMAGE` to override the default
local image tag. The preflight is not a container-based devbox runtime and does
not prove Lima boot, mounts, KVM, provisioning, or readiness. VM-affecting
changes must still pass the fresh-L2 checklist in the
[Lima guide](lima/README.md#acceptance-checklist).

The #319 backend matrix explicitly exercises kind+Docker CE, kind+Podman,
Minikube+Docker CE, Minikube+Podman, and Minikube+KVM2. It pins kind 0.33.0's
Kubernetes 1.37.0 node image by digest and starts Minikube with Kubernetes
1.37.0; Minikube and kubectl versions are pinned in `lima/tool-versions.json`.
Under current policy, Docker RPM versions are selected from Fedora stable when
a VM is first provisioned or recreated.
Every smoke uses a digest-pinned BusyBox workload. Validators require explicit
driver selection and never fall back or skip. Tests verify the actual
Docker/Podman node resource or KVM2 libvirt L2 domain, then delete the cluster
and audit resources.
Minikube Docker, Podman, and KVM2 profiles each use 2 CPUs/4 GiB and run
sequentially within the 8-CPU/16-GiB Lima L1. See the
[Lima guide](lima/README.md) for exact invocations and driver/resource notes.

The per-user lock serializes full test commands across worktrees. Full
`fast-check` runs include signal/process-group regression tests that timed out
when run concurrently, so use the lock shown above; targeted parallel-safe
tests can still run concurrently. See
[`docs/test-runtime.md`](docs/test-runtime.md) for measured baselines,
resource-collection commands, and concurrency guidance.
The lock waits up to 3600 seconds by default (configurable up to 86400 seconds).

Pytest markers are `unit`, `unit_serial`, `vm`, `recursive`, `e2e_kind`,
`cold_bootstrap`, and `e2e_inference`. `unit_serial` keeps process/signal
regression tests out of the parallel-safe worker pool. The inference tests call
real provider APIs and are excluded
from routine validation; run them only when intentionally using provider
credentials. A missing VM capability is reported as an infrastructure limit,
not as a product-test failure. CI runs unit/pre-commit checks and the
provisioned VM tier; recursive tests run on relevant changes and on the nightly
schedule.

## Tool-version maintenance

`lima/tool-versions.json` is canonical for actively manifest-pinned tools. Lima
provisioning, CI, pre-commit, and Renovate consume or validate active entries.
It retains version metadata for `docker_ce`, `containerd_io`, and
`docker_buildx_plugin`, all currently marked `consumers.lima: false`; those
values are not current install pins, and Renovate updates for the records are
disabled. For rollback only, the embedded provisioner uses the exact version
values when a pre-#412 live manifest marks all three entries
`consumers.lima: true`. This lets a VM using the new provisioner boot after the
checkout is switched back to a pre-#412 checkout if Fedora stable still offers
those package versions; that availability is not guaranteed. Current policy
does not pin Docker versions. When changing an active pin, run:

```shell
python3 scripts/validate_tool_versions.py
python3 scripts/verify_provenance.py
```

Run the availability check when changing Docker RPM policy or Fedora release
inputs:

```shell
uv run --isolated --no-sync python scripts/check_docker_rpm_availability.py
```

The Fedora 44 CI gate checks all four RPMs and HEADs the newest artifacts
independently on x86_64 and aarch64, reporting each architecture's newest EVRs;
they need not match. This is an availability gate, not an exact manifest
version check or dependency solver. DNF signature verification and the x86_64
VM tier remain authoritative for package integrity and runtime compatibility;
aarch64 runtime behavior is not covered by that gate.

Every tool and downloaded agent skill in the manifest declares an explicit
`integrity` policy: `sha256` or `version-only`. The checksum-managed release
binaries—Hadolint, uv, Antigravity CLI, Lima, kind, Minikube, ast-grep, Krew,
and Atlassian CLI (`acli`)—have separate amd64/arm64 artifact records with exact
upstream versions and SHA-256 digests. Renovate's regex manager models GitHub
release assets as `github-release-attachments` dependencies. For acli, separate
custom datasources extract each Linux URL's version and its following SHA-256
line from Atlassian's official Homebrew formula. Each checksum group requires
three updates, so Renovate waits for the version alias and both architectures
before opening a PR. CI validates the aliases and checks the declared release
assets; the verifier runs in check-only mode. The ast-grep agent-skill archive
remains SHA-256-verified at its pinned commit.

The deliberate version-only v1 exceptions for direct downloads are Node, Go,
rustup, Helm, and kubectl. They remain exact HTTPS version/commit pins, but are
**not SHA-256-verified**. Go retains Renovate's timestamped `golang-version`
datasource and the global 10-day release-age gate. Although go.dev's JSON feed
publishes Linux hashes, it lacks timestamps to join to the version datasource,
so Go is version-only in v1. Other actively managed package-manager tool pins
are likewise marked `version-only` because the manifest does not carry package
artifact digests. acli uses Atlassian's official Homebrew formula for its
version and both architecture digests. Its feeds have no release
timestamps, so a scoped `timestamp-optional` rule lets the acli group update
without the global 10-day wait. All other dependencies keep that gate unchanged.

Version-only direct downloads rely on HTTPS and the VM trust store, which
includes the repository's internal Red Hat CA roots as well as public roots;
those internal CAs are part of the TLS integrity boundary for these pins.

Offline tests exercise per-architecture regex replacement, GitHub release
attachment matching, the configured acli JSONata transforms against a formula
fixture, and provenance verification. A real Mend-hosted Renovate run is still
required to prove that the hosted bot creates both architecture updates in one
PR.

Review any change to `provenance.url_templates` against the base branch: those
URLs select the assets checked by CI, and Renovate should only update the
artifact version/digest records, not their provenance templates.
Active tool-manifest updates are applied when the VM next starts (for example,
run `devbox --stop` and then `devbox`). For scripted manifest refresh followed
by a command, use `devbox --stop && devbox -- <command>` (for example,
`devbox --stop && devbox -- git status`). Changes to Fedora package sets or to
embedded Lima provisioning/template files, including Docker RPM selection,
require `devbox --recreate`.

## Repository map

```text
.
├── .github/          # CI, Renovate, issue forms, and pull-request template
├── lima/             # VM template, provisioning, pinned tools, and VM skills
├── scripts/          # Test wrappers and manifest/provenance validation
├── tests/unit/       # Fast isolated tests
├── tests/vm/         # Provisioned-VM, recursive, and kind tests
└── devbox            # VM-only launcher
```

See [`AGENTS.md`](AGENTS.md) for worktree conventions, issue triage, and the
authoritative pull-request CI/merge wait procedure.
