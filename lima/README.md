# devbox Lima VM

This directory holds the Lima template for the **VM-only devbox**. A single
Fedora guest runs OpenCode directly inside it with manifest-pinned software
tools and a Fedora-provided C/C++ development toolchain. Docker CE runs as the
rootful system daemon inside the guest and is the default Docker API runtime;
Podman is a separate rootless runtime for explicitly selected workflows.
Nested virtualization supports L2 test VMs, kind, and minikube. Project files
are shared at their host paths inside the VM. Host-shared directories are
protected from the package builder; configuration and credentials are mounted
behind a root-owned parent and exposed only to the guest user.

Issue [#267](https://github.com/JohnStrunk/my-sandbox/issues/267) provides the
minimal bootstrap environment; this full template completes the VM-native
design tracked by [#280](https://github.com/JohnStrunk/my-sandbox/issues/280).

## Why a VM

The VM-native design supports nested virtualization for L2 tests and project
tools while keeping OpenCode and the development toolchain in one guest. The
minimal bootstrap established the VM; this full template provisions the pinned
toolchain and operator profile in that same environment.

## One-time host preparation (Fedora)

1. **Lima ≥ 2.1.3** (the floor for the CVE-2026-53657 guest-agent fix,
   GHSA-2j9v-p4xj-cjw2). Lima is not packaged for Fedora; install the
   upstream release tarball (adjust the version as long as it is ≥ 2.1.3):

   ```shell
   curl -fsSL \
     "https://github.com/lima-vm/lima/releases/download/v2.2.0/lima-2.2.0-Linux-$(uname -m).tar.gz" \
     -o /tmp/lima.tgz
   sudo tar -C /usr/local -xzf /tmp/lima.tgz
   ```

2. **QEMU and UEFI firmware** (Lima's qemu driver does not bundle them):

   ```shell
   sudo dnf install -y qemu-kvm qemu-img edk2-ovmf
   ```

3. **`/dev/kvm` access**: add yourself to the `kvm` group
   (`sudo usermod -aG kvm "$USER"`, then log out/in). Keep the device owned
   by `root:kvm` with mode `0660`; do not make it world-writable.

4. **Nested virtualization check** (required: L2 test VMs, minikube, and
   kind inside the devbox need it). Lima ≤ 2.2 does **not** fail fast
   when the host KVM module has nesting disabled — under the qemu driver
   the template's `nestedVirtualization: true` is inert there (qemu
   support for the flag lands after v2.2.0). Guest CPU nesting comes
   from Lima's default host-CPU passthrough, so this manual check and
   the readiness probe's VMX/SVM check are the actual guards:

   ```shell
   cat /sys/module/kvm_intel/parameters/nested   # Intel: expect Y or 1
   cat /sys/module/kvm_amd/parameters/nested     # AMD: expect 1
   ```

   If it is off, enable it and reboot (Intel example):

   ```shell
   echo "options kvm-intel nested=1" | sudo tee /etc/modprobe.d/kvm-intel.conf
   ```

5. **Kernel update discipline**: nested virtualization is always on, so a
   stale host kernel is a standing exposure. Keep unattended upgrades
   (for example `dnf-automatic`) enabled; reboots to apply a new kernel
   also restart the VM, which stop/start handles cleanly.

6. **Host directories**: the mounts below must exist on the host (Lima
   creates them if missing). Make sure the essentials are in place:

   ```shell
   mkdir -p ~/src ~/kb
   git clone git@github.com:JohnStrunk/my-sandbox.git ~/src/my-sandbox
   # Knowledge base at ~/kb (see the knowledge-base skill for bootstrap)
   ```

   The host `~/.config/{gh,gcloud,acli,gws,opencode}`, `~/.coderabbit`,
   `~/.local/share/opencode`, and `~/.agents` are shared as-is if
   present.

## Creating the VM

The first invocation of `devbox` automatically creates the `devbox` instance
from this checkout's `devbox.yaml`, then starts it. Keep the `my-sandbox`
checkout under the shared `~/src` mount so the VM can read its template,
provisioning scripts, and tool manifest. The launcher passes the resolved
`~/src` and checkout paths, the `~/kb` path, the host's global Git identity,
and the explicit `VmLevel=L1` marker value to Lima; no separate `limactl start`
command is needed. Host directories under
`~/src` and `~/kb` are created by Lima when they do not already exist.

The first boot downloads the Fedora 44 cloud image, installs the full toolchain,
prefetches the Playwright browser and Semble model, and runs the readiness
probe; expect several minutes. Subsequent starts are much faster. Provisioning
re-runs idempotently on every start and reads `lima/tool-versions.json`
from the shared checkout. Third-party npm/Python packages, browser/model
prefetch, and automatic version checks run as `devbox-toolbuilder`, a separate
unprivileged account with no access to host mounts. The readiness probe checks
a root-owned stamp from the builder's manifest check rather than running
package commands as the credential-capable guest.

**Note:** Lima embeds the template and its provisioning scripts into the
instance at create time. Readiness probes must be inline
`probes[].script` entries with a `#!` line; unlike provisioning, a local
`probes[].file` path is treated as a URL locator. The inline script is
kept in sync with `probe-readiness.sh`, and a unit test checks the copy.
Later changes to the embedded `lima/provision-vm-level.sh`,
`lima/provision-system.sh`, `lima/provision-user.sh`, or `lima/devbox.yaml` do
**not** propagate to an existing instance; recreate it to pick them up (see
[Recreating the VM](#recreating-the-vm)). `lima/provision-system.sh` also
embeds the expected SHA-256 of `lima/fedora-packages.sh`. At every start,
provisioning copies the live helper from the shared checkout to root-owned
storage and verifies it against that creation-time digest before sourcing it as
root. If the helper changes, including its package set, an existing VM rejects
the live helper during provisioning on its next start and cannot complete
provisioning until recreated with `devbox --recreate`. The embedded marker
provisioner records its own digest for the provisioning fingerprint; restarts
never read it from the creation-time checkout. `lima/provision-tools.sh`, the
tool manifest, and the root-owned tool assets are read from the checkout at
every start. Version-only changes in the live tool manifest are applied on
stop/start without recreating the VM. VMs created before issue #455 lack the
`VmLevel` marker and must be recreated; the template now requires an explicit
`VmLevel` parameter.

Ruby's Fedora archive setup and package-availability preflight run during
embedded system provisioning. Readiness checks require the installed `ruby`
command; `devbox-toolchain-check` verifies its manifest version. Existing VMs
must use `devbox --recreate` to pick up embedded provisioner changes;
manifest-only Ruby pin changes apply after a VM restart.
The Go-linter, `actionlint`, and `yamllint` pins and installers are read from
the live checkout at VM start. The readiness command list is embedded in the
Lima template;
existing VMs must use `devbox --recreate` to adopt the new readiness checks. A
normal restart applies pin/installer changes but leaves the embedded list
unchanged; recreation loses VM-local state.

### GitHub Actions and YAML checks

Run `actionlint` from the repository root when inspecting GitHub Actions
workflows. For YAML syntax/style checks, use
`yamllint --strict -c <project-config> <files>` with the project's config and
explicit files. `devbox-toolchain-check` verifies both manifest-pinned versions.
If a command is unavailable, use the repository's configured CI or pre-commit
check if present; otherwise report it unavailable. Do not bootstrap an
unpinned binary.

## Using the VM

```shell
cd ~/src/my-project
devbox                     # shell at the same project path in the VM
devbox opencode            # start OpenCode in the current project
```

The top-level [`devbox`](../devbox) launcher is VM-native by default. It
validates that the current directory is in a mounted host path, ensures the VM
is running, and uses Lima's `--preserve-env` with a strict credential/provider
allowlist. Unrelated host environment variables are not forwarded. The
allowlist contains the supported provider names and credential-group rules.
For a low-level host-side shell, `lima/devbox-shell`
uses the same filtered environment and starts the VM if needed.
The host launcher forwards EnMaaS only when `ENMAAS_URL` and `ENMAAS_API_KEY`
are both non-empty and the URL uses HTTPS. The `devbox opencode` launch path
validates the full URL before OpenCode starts; malformed endpoints fail closed.
The endpoint must be an ASCII URL with a valid DNS or IP literal hostname.
Numeric or hexadecimal-looking DNS suffixes and scoped IPv6 addresses are
rejected to avoid URL-parser interpretation differences. With the complete
pair, direct provider keys and the Anthropic base URL are removed from the guest
environment. Provider and model settings are user-managed in
`~/.config/opencode/opencode.jsonc`, not generated by devbox. For each provider
routed through EnMaaS, keep the endpoint and gateway key together in its
`settings` object:

```jsonc
"env": [],
"settings": {
  "baseURL": "{env:ENMAAS_URL}",
  "apiKey": "{env:ENMAAS_API_KEY}"
}
```

Devbox validates the forwarded endpoint but does not inspect or rewrite this
user-managed provider mapping. `env: []` disables ordinary provider-key
fallback, so those entries will not use direct provider credentials when the
EnMaaS pair is absent. A project `opencode.json(c)` can override the global
provider endpoint while `{env:ENMAAS_API_KEY}` still resolves from the forwarded
environment, so only use the key with trusted projects. The inline overlay's
baseline policies and permissions remain higher-precedence; provider routing
is intentionally user/project-managed. To keep `do-one-issue` working, define
`rits/zai-org/glm-5-3` under `providers.openai.models` in the global config. The
tested model entry is:

```jsonc
"models": {
  "rits/zai-org/glm-5-3": {
    "name": "GLM 5.3 (curvebender)",
    "limit": { "context": 262000, "output": 128000 },
    "capabilities": {
      "tools": true,
      "input": ["text"],
      "output": ["text"]
    },
    "variants": [
      { "id": "low", "settings": { "effort": "low" } },
      { "id": "high", "settings": { "effort": "high" } },
      { "id": "max", "settings": { "effort": "max" } }
    ]
  }
}
```

Models.corp forwarding is separate and additive. Devbox forwards
`MODELSCORP_URL` and `MODELSCORP_API_KEY` only as a complete, non-empty pair and
requires an HTTPS scheme. That check is scheme-only: devbox does not fully parse
or validate `MODELSCORP_URL`; endpoint validation is user-managed in OpenCode
configuration. Unlike a complete EnMaaS pair, a Models.corp pair does not itself
unset `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, or `ANTHROPIC_BASE_URL`, so EnMaaS
behavior remains unchanged. Project OpenCode config can override provider
endpoints while `MODELSCORP_API_KEY` remains available in the environment; use
forwarded Models.corp credentials only with trusted projects.

After creating and validating the VM, enable optional host-login autostart to
avoid starting it manually after reboot:

```shell
limactl autostart enable devbox
```

OpenCode's managed background service inherits these variables when it
starts. Provisioning intentionally does not pre-start the service without
credentials; the first `devbox opencode` command starts it with the generated
runtime config. A bare `opencode` command from an arbitrary VM shell bypasses
the config generator and guest-side full URL validation, so do not use it to
start the managed service. If you did, stop that service once from the VM
(`opencode service stop`) before retrying with host-side `devbox opencode`.

When the command is `opencode` (including `opencode run`), the helper builds
`OPENCODE_CONFIG_CONTENT` inside the VM immediately before starting the CLI.
The generated overlay keeps the baseline provider-use policies and permission
rules, always enables the local Semble and remote Miro MCP servers, and gates
Context7, The Source, and Tavily websearch on their complete credential groups.
The overlay does not generate provider or model entries; the EnMaaS pair is
still forwarded to OpenCode when complete and validated before launch.
Generated integration credentials use `{env:NAME}` references only, so secret
values stay in the allowlisted process environment. The overlay is in-memory
only and does not edit the host-shared `~/.config/opencode` configuration.

The dedicated L1 OpenCode state preserves model favorites across VM recreation.
Favorites for providers no longer present in your user OpenCode configuration
are not rewritten and will no longer resolve; remove those stale favorites and
select an available provider and model from that configuration.

The Source MCP uses the committed `lima/the-source/uv.lock` dependency graph
and an immutable source commit. Its wrapper installs that locked environment
without credentials, forwarding the Rust toolchain locations (`RUSTUP_HOME` and
`CARGO_HOME`) when they are set so a dependency without a prebuilt wheel can
still be built from source. It then starts the child with only its own
credentials, `HOME`, a minimal `PATH`, and the pinned CA bundle; OpenCode's
unrelated provider tokens are not inherited by that process.

GitHub operations use the forwarded `gh` CLI and host `gh` authentication.
This gh-only policy is recorded in
[issue #275](https://github.com/JohnStrunk/my-sandbox/issues/275).
Before restarting a service from an older devbox release, ensure the global
provider and model entries above are present; the new runtime overlay no longer
supplies them.
OpenCode's one VM-local service loads the runtime config at startup and serves
project sessions across the same-path `~/src` mount. If credentials change while
the service is running, stop and restart the service from a `devbox` shell so it
inherits the updated environment. Changes to the global config or generated
overlay also require a restart for the new settings to take effect. If the
service still has a provider config generated by an older devbox release
loaded, restart it once to discard that config; this interrupts active
sessions:

```shell
devbox bash -lc 'opencode service stop'
devbox opencode
```

### Miro MCP with OAuth

The generated devbox overlay (`lima/opencode_config.py`) always defines the
`miro` server (`https://mcp.miro.com/`) with OAuth (`"oauth": {}`). Do not
edit `~/.config/opencode/opencode.jsonc` to add `miro`. The entry sets no API
token or `headers`, and OAuth requests the Miro server default scopes
(`boards:read boards:write openid email`). OpenCode selects the OAuth
callback port, and Lima forwards that guest loopback port to the host browser.

The issue 556 trial measured these OAuth behaviors on OpenCode v2.3.2.

If you followed the issue 556 procedure, remove the `miro` block from both
`~/.config/opencode/opencode.json` and `~/.config/opencode/opencode.jsonc`,
then restart the managed service. The overlay now supplies the entry. OpenCode
keeps global keys that the overlay does not set, so a stale global entry can
keep `callback_port: 38471` in the merged config. If that port is in use,
`opencode mcp auth miro` fails.

Accepted risks for always-on Miro MCP:

- Red Hat classifies Miro as RH-Restricted (+PII).
- The granted token can write to and delete board items, and
  `canvas_update_from_svg` can delete widgets.
- After authentication, every OpenCode session loads the Miro tool
  definitions.
- OpenCode stores the OAuth credential in the host-visible
  `~/.local/share/opencode/opencode.db` database.

OpenCode v2 stores the Miro access and refresh tokens in table `credential`
of `~/.local/share/opencode/opencode.db`. Because that directory is a host
mount, the token is host-readable. The database file mode is `0600`, so any
container or VM that mounts it with file-owner or root access can read the
token. The directory is outside the VM lifecycle, so the database persists
across `devbox --stop` and `devbox --recreate`. See
[Miro MCP OAuth credential](mount-policy.md#miro-mcp-oauth-credential-558)
for the storage decision and trade-off.

Run authentication, sessions, and logout only inside the VM. Never run
OpenCode against the shared database from the host or with `--standalone`.

1. From the host, restart the managed OpenCode service so it loads the
   overlay:

   ```shell
   devbox bash -lc 'opencode service stop'
   devbox opencode
   ```

   Stopping the service interrupts active sessions, and `devbox opencode`
   starts the TUI.
2. Open a second host terminal, start a `devbox` shell in the VM, and run
   `opencode mcp auth miro`. If OpenCode reports that the callback port is in
   use, stop the process that uses that port and retry.
3. Complete sign-in in the host browser. Wait for the CLI to print
   `Connected to miro` and `Done`.
4. In an OpenCode session, verify identity with `user_who_am_i`. Then create
   and delete a test item on a scratch board to confirm write access.
5. When you no longer need access, run `opencode mcp logout miro` inside the VM
   to remove the stored credential from `~/.local/share/opencode/opencode.db`.
   Then revoke the app in your Miro account settings. Database copies and
   backups keep the token, so delete them when full removal is necessary.

Note on rollback: `opencode mcp logout miro` removes only the stored
credential. The overlay keeps the server enabled. After the next sign-in, the
tool definitions load in every session again. To remove the server, use a
devbox release without this overlay entry or revert the overlay change.

See [issue 556 walkthrough](../docs/issue-556-miro-mcp-oauth-walkthrough.md) for
the trial evidence.

#### Miro board history

Use Miro Board history to recover deleted items:

- **Activity:** Open the board sidebar, open Board history, and open Activity.
  Click Restore on the deleted object. Board editors can use Activity, not
  visitors. It covers items deleted in the current session, items deleted
  within 30 minutes after a session ends, and otherwise the last 1000 deleted
  objects. Miro keeps Activity history for 90 days.
- **Versions:** Open the board menu and select Board > History > Versions.
  Select a version, and restore it as a separate board. Only paid teams can
  use Versions, not free teams. Miro keeps Versions for 90 days.

See [Miro MCP OAuth credential](mount-policy.md#miro-mcp-oauth-credential-558)
for details.

#### The staged `miro` skill

`provision-user.sh` stages a small local skill at
`~/.agents/skills/miro/SKILL.md` after the host mount. It is not a copy of
the upstream miroapp/miro-ai skills. The skill covers:

- Run `user_who_am_i` first. Prefer read operations by default.
- A full board URL (or a `?moveToWidget=<id>` scoped URL) for every prompt.
  The agent must not guess a board ID or URL.
- Frame scoping for boards with more than a few hundred widgets.
- Write safety. Writes go to a scratch board or a board the user approved.
  Board history is the recovery path.
- `canvas_update_from_svg` deletes items that the new document does not
  contain. Treat it as destructive.
- One team per connection, the daily caps, and the 2026 tool renames.
- Sign-in with `opencode mcp auth miro` and credential removal with
  `opencode mcp logout miro`.
- RH-Restricted (+PII) data handling and the web-UI fallback.

A fresh session on a new or recreated VM discovers the skill
automatically. Existing VMs must use `devbox --recreate` to adopt this
change. A normal restart keeps the create-time provisioner. Recreation
loses VM-local state.

### Toggle managed OpenCode debug logging

Use the top-level `devbox` flags before the command to change the persistent
log level on the shared managed service:

```shell
devbox --debug opencode                         # enable debug for all service sessions
devbox --debug opencode run "reproduce the issue" # headless OpenCode run
devbox --no-debug opencode                      # disable debug logging again
```

With no stored preference, debug logging is off by default. `--debug` starts
the managed service with `OPENCODE_LOG_LEVEL=DEBUG`; `--no-debug` starts it
without that override. With neither flag, devbox leaves the preference and
active service unchanged. It refuses to launch if the persisted service config
or an already-running service conflicts with the stored preference, rather than
silently changing the setting or claiming it is active. The preference is
stored in the dedicated devbox OpenCode state directory, not the host-shared
OpenCode configuration, and survives VM recreation. It applies to every project
session served by this VM-local service and is not a host environment variable,
so the strict host-to-VM allowlist is unchanged. If the host-shared OpenCode
service configuration contains a conflicting persisted `OPENCODE_LOG_LEVEL`,
devbox prints the `opencode service unset env OPENCODE_LOG_LEVEL` recovery
command rather than claiming the request took effect.

When an explicit flag does not match the running service process's actual log
level, devbox warns and stops the service; this may interrupt active sessions.
The OpenCode command being launched then starts it with the requested setting.
If the service already has the requested level, it stays running. The
preference persists for later OpenCode invocations until the opposite flag is
used. When a flag is used with a shell or another command, devbox also exports
the selected level into that command's guest environment. On `--recreate`, a
debug option applies to the fresh VM's shell or follow-on command; `--stop` and
`--delete` reject debug options. A non-OpenCode command does not start the
service, so the setting takes effect on the next OpenCode invocation.

The VM writes logs to `~/.local/share/opencode/log/opencode.log`; this directory
is a writable host mount, so the host-side path is also
`~/.local/share/opencode/log/opencode.log`. Logs remain on the host after debug
logging is disabled or the VM is recreated/deleted. `--no-debug` does not erase
existing logs; remove them manually when they are no longer needed. Before
launching OpenCode, devbox restricts the host-shared log directory to mode
`0700` and the log file to `0600`. This keeps logs private even if the managed
daemon creates or replaces a log file with broader default permissions.
OpenCode logs are sensitive at every log level and may include prompts, process
arguments, file paths, and file content; debug mode adds more detail.
Review and redact logs before sharing them; remove credentials, authorization
headers, and other sensitive data.

The schema-drift test runs against the manifest-pinned VM binary and an isolated
home/config directory, leaving the mounted global config untouched:

```shell
cd ~/src/my-sandbox
./scripts/sanitized-test.sh --guest-vm -- \
  env UV_PROJECT_ENVIRONMENT="$UV_PROJECT_ENVIRONMENT" \
  uv run --extra test pytest -q tests/unit/test_lima_opencode_config.py
```

The test is skipped outside the provisioned VM; there it asserts that
`opencode --version` matches the tool manifest and that `opencode debug config`
accepts the generated overlay alongside a representative user-managed EnMaaS
provider/model config.

`do-one-issue` keeps its Git and GitHub work in the VM: the host-side script
uses `devbox` only to run `git switch/pull` and the headless `devbox opencode
run --agent build ... --file .opencode/commands/grab-issue.md` command at the
mounted checkout path. The task instructions handle issue assignment, worktree
implementation, PR creation, and the documented CI/merge wait using the VM's
forwarded `gh` authentication. Its headless run selects
`openai/rits/zai-org/glm-5-3`, so that model must be defined in the user-managed
global OpenCode config; devbox no longer supplies it.

Inside the VM the guest home (`/home/<user>.guest`) is VM-local, with
symlinks for the shared paths, so ordinary commands work from `~`:

```shell
repo="$(dirname "$(dirname "$(readlink -f /etc/devbox/tool-versions.json)")")"
cd "$repo" && git status
```

Launch OpenCode from the host with `devbox opencode` so the allowlisted
credentials and generated runtime configuration are applied to the shared
service.

The existing worktree workflow carries over unchanged: `.worktrees/`
under the repo works inside the VM because the same-path `~/src` mount makes
the worktree `.git` pointers (which reference host-absolute paths) resolve
identically. The `~/kb` mount has a separate same-path alias for its worktree
metadata. One caveat: `uv sync` in a checkout or worktree puts
`.venv` on the shared `~/src` mount — see
[`.venv` lives on the shared mount](#venv-lives-on-the-shared-mount)
below.

Files created through the mounts are owned by your host uid (guest user
mirrors the host user), so edits made in the VM appear on the host and
vice versa.

### Fedora-provided C/C++ toolchain

The VM provides GCC/G++, GNU Make, CMake, GDB, Ninja, and pkg-config. These
tools use Fedora package versions rather than pins in
`lima/tool-versions.json`. The Fedora RPMs are `gcc`, `gcc-c++` (provides
`g++`), `make`, `cmake`, `gdb`, `ninja-build` (provides `ninja`), and
`pkgconf-pkg-config` (provides `pkg-config`).
The existing `gcc`, `make`, and `glibc-devel` packages remain in the shared
package set; the additional development RPMs (`gcc-c++`, `cmake`, `gdb`,
`ninja-build`, and `pkgconf-pkg-config`) are VM-only and are not installed by
the Fedora container preflight.

The readiness probe requires these commands, and `devbox-toolchain-check`
reports their installed versions without enforcing manifest pins. Existing VMs
need `devbox --recreate` to install these RPMs; recreation loses VM-local state.
Stop/start applies active manifest-only tool updates.

## Stop/start

```shell
devbox --stop          # graceful stop
devbox                 # start on demand, then enter the current directory
devbox --recreate      # create a fresh VM, then open its interactive shell
devbox --recreate -- true # non-interactive recreation
devbox --recreate -- git status   # run a command in the fresh VM
devbox -r -- opencode            # short form
devbox --stop && devbox -- git status # apply tool/manifest updates, then run a command
devbox --delete        # unprotect and remove the VM; do not recreate it
```

VM-local state (the guest home, VM-local caches, and nested Podman storage)
lives on the VM disk; scoped host mounts, including the dedicated OpenCode L1
state directory, persist independently. Inside the guest,
`~/.local/share/opentunnel` links to
`~/.host-config/local/state/devbox-opencode/opentunnel` so the OpenTunnel remote
identity survives `devbox --stop`, `devbox --recreate`, and
`devbox --delete`. That subdirectory
inherits the same host-visibility exposure class as the rest of the dedicated
mount. Provisioning re-runs on every start
and is idempotent. VMs created before this change embed the previous
provisioning at creation time, so they cannot migrate a VM-local identity on
their own; see the one-time rescue in
[Recreating the VM](#recreating-the-vm) below.
Third-party package installs and automatic version checks
run as the isolated `devbox-toolbuilder` account; it cannot traverse the
root-owned `~/.host-config` parent or the protected parent of `~/src`. The KB
alias points into the protected mount tree. Provisioning verifies these
boundaries directly and refuses to protect a `SrcPath` parent inside the guest
home.

`--recreate` validates that the caller's current directory is mounted before
deleting anything, including when no follow-on command is supplied. It
unprotects and deletes an existing configured VM (restoring protection if
deletion fails), then creates a fresh VM from the active checkout's
`lima/devbox.yaml` and waits for Lima's readiness checks. If no VM exists, it
creates one directly. After the fresh VM is ready, an optional command runs
with its exact argv from the mapped directory through the ordinary `devbox`
guest runner, including its filtered host environment and OpenCode runtime
configuration; `devbox` returns the command's exit status. Without a command,
it opens the normal interactive shell in the new VM. Put `--` before a command
whose first argument begins with an option.
After the lock is released, a concurrent lifecycle action may win, so the
follow-on command can fail rather than restarting the VM.

`devbox` compares a running VM's provisioning fingerprint with the current
checkout and warns when they differ. Stop and start the VM to apply active
manifest-only tool changes. Fedora package-set changes and edits to
`lima/devbox.yaml` or embedded provisioning scripts, including the Docker RPM
policy, require `devbox --recreate`. The command uses the current checkout's
template and provisioners rather than the old instance's embedded copy.
Recreation is destructive to VM-local state but preserves host-mounted
projects, configuration, and the dedicated OpenCode L1 state. Bare
`devbox --recreate` opens the normal interactive shell after readiness; use
`devbox --recreate -- true` for non-interactive automation. To refresh active
tool-manifest updates and then run a scripted command, use
`devbox --stop && devbox -- <command>`.

`devbox -d` / `devbox --delete` removes the configured Lima instance without
starting or recreating it; running it again when the instance is absent is
successful. This explicit destructive option also removes Lima's protection
before deleting. The VM disk and all guest-local state are lost, but files on
host-mounted paths (including `~/src`, `~/kb`, host configuration, and the
dedicated OpenCode L1 state) survive. A later ordinary `devbox` invocation can
create a fresh instance from the current checkout's template.

### Tool-version updates and drift

Provisioning reads `lima/tool-versions.json` from the shared checkout on
every start. It stores the root-owned embedded system-script and marker-helper
digests in `/var/lib/devbox-vm/` and the combined manifest, embedded-script,
and tool-asset fingerprint in the VM-local
`~/.local/share/devbox-toolchain/provisioning.fingerprint`.
When the manifest changes for an active Lima tool, provisioning reports the
drift, installs active pins, and runs `devbox-toolchain-check` as the isolated
builder. After it succeeds, provisioning records the new fingerprint and a
root-owned manifest stamp. The readiness probe checks that stamp and does not
execute third-party package commands with host credentials mounted.
The `devbox-toolchain-check` command remains available for manual use as the
current guest user. Apply an active version-only tool bump without rebuilding
the VM:

```shell
repo="$(dirname "$(dirname "$(readlink -f /etc/devbox/tool-versions.json)")")"
git -C "$repo" pull --ff-only
limactl stop devbox
limactl start devbox
```

Changes to `lima/provision-vm-level.sh`, `lima/provision-system.sh`,
`lima/provision-user.sh`, or `lima/devbox.yaml` are embedded at VM creation and
still require the [recreate procedure](#recreating-the-vm). Changes to
`lima/fedora-packages.sh` also require recreation: an existing VM's embedded
expected digest rejects a changed live helper on its next start. The
non-embedded `lima/provision-tools.sh` helper is refreshed on each start. The
`devbox-toolchain-check` command reports active manifest-pinned Lima
tools at their exact versions and the installed versions of operator
tools, including the C/C++ toolchain. Docker RPM versions are not
exact-version assertions in this check. `--tool <name>` checks a single
entry. The checker accepts the manifest name and its hyphenated form
(`golangci_lint` or `golangci-lint`) plus operator command names such as
`gcc`. If the checker rejects a name, run `command -v <tool>` instead.
`--json` prints one machine-readable object with the canonical search
path, the inherited `PATH`, and one record per checked entry. The checker
resolves commands through the canonical devbox directories (including
`/var/lib/devbox-toolbuilder/.local/bin`) rather than trusting the
inherited `PATH`, so a minimal shell environment cannot cause a false
missing result.

System provisioning writes a root-owned wrapper at
`/usr/local/bin/devbox-toolchain-check`; that directory is on the minimal
`PATH`, so the check works without a login shell. The provisioner is embedded
at VM creation, so a VM created before this change needs
`devbox --recreate` to get the wrapper.

### Docker CE and Podman runtimes

With the current manifest's `consumers.lima: false` flags for `docker_ce`,
`containerd_io`, and `docker_buildx_plugin`, fresh or recreated VMs request the
unversioned DNF5 package names `docker-ce`, `docker-ce-cli`, `containerd.io`,
and `docker-buildx-plugin` from Docker's official Fedora stable repository; DNF
selects the latest compatible signed set for the guest architecture. The
stored versions are not current install pins. This is an intentional
stable/recreate-only cadence: a complete set is not refreshed on ordinary
restarts, and a long-lived VM may lag Fedora stable until `devbox --recreate`.

If the set is absent or partial, boot provisioning retries all four unversioned
names. DNF5 `install <name>` does not upgrade already-installed named packages:
missing components can be installed from current metadata while installed
siblings stay as-is. A partial repair can leave mixed versions and
does not guarantee a coherent newest set. Recreate to install a coherent
newest compatible set. Fedora stable metadata is mutable, so recreation is not
bit-for-bit package-reproducible and newest EVRs may differ between x86_64 and
aarch64.

For rollback compatibility, if the embedded provisioner reads a pre-#412 live
manifest where all three Docker entries have `consumers.lima: true`, it uses
their exact version values. This lets a VM created with the new provisioner
boot after the live checkout is switched back to a pre-#412 checkout if Fedora
stable still offers those package versions; that availability is not
guaranteed.
This path is only for old checkouts, and current policy does not pin Docker
versions. Mixed, missing, or invalid consumer flags are rejected rather than
selecting a policy.

DNF verifies repository metadata and package signatures with the committed,
SHA-256-pinned Docker key
(`060A 61C5 1B55 8A7F 742B 77AA C52F EB6B 621E 9F35`, `gpgcheck=1`,
`repo_gpgcheck=1`). The Docker repo is disabled for ordinary guest `dnf`
operations and enabled only for Docker install or repair. Provisioning skips
third-party RPM scriptlets as root. Docker CE remains separate from Podman; it
is not a wrapper or the `podman-docker` package.

The boot readiness check and Docker preflight validate the expected RPM names
and guest architecture, Docker signing-key identity, official repository
configuration and signature policy, and rootful Docker service/API identity and
health. Under current floating policy, these checks do not require exact Docker
RPM versions; `devbox-toolchain-check` excludes Docker RPMs. The rollback
install mode above enforces exact legacy versions when all three flags are
`true`.
The Fedora 44 CI availability gate verifies all four RPMs and HEADs the newest
artifacts independently on x86_64 and aarch64. Re-run it locally with
`uv run --isolated --no-sync python scripts/check_docker_rpm_availability.py`.
It reports the newest EVRs for each architecture, which need not match. This is
an availability check only, not a dependency solver. The provisioned x86_64 VM
tier exercises runtime compatibility; aarch64 runtime behavior remains
unverified.

Docker runs as the rootful system daemon inside the Lima guest. Buildx is
available through `docker buildx`; the optional `docker-compose-plugin` RPM is
not installed, so `docker compose` remains unavailable. For BuildKit image
builds, explicitly select the default local Docker context and unset inherited
endpoint overrides:

```shell
env -u DOCKER_HOST -u DOCKER_CONTEXT DOCKER_BUILDKIT=1 \
  docker --context default build --tag my-image .
```

This invokes BuildKit and supports BuildKit-only Dockerfile features such as
`FROM --platform=$BUILDPLATFORM`. Do not use Docker's deprecated legacy
builder for Dockerfiles that require BuildKit. Only the default `docker` driver
is covered by this profile. Custom `docker-container`, `remote`, or
`kubernetes` builders and `--allow` entitlements are outside the supported
profile and require separate review. Custom drivers may introduce unpinned
BuildKit images or external endpoints; `--allow` entitlements expand build
privileges. If Docker Buildx is unavailable or a rootless build is preferred,
`podman build` is an alternative for workflows it supports, but it is not a
drop-in replacement for BuildKit-only features. Podman and Docker have separate
image stores; images must be rebuilt or explicitly transferred when switching
runtimes.

Docker package selection and readiness checks live in the embedded Lima system
provisioner and template. Existing VMs can keep using their installed versions,
but must be recreated with `devbox --recreate` to adopt the current floating
policy; a normal restart does not update a complete package set. Recreation
loses VM-local state.

Provisioning enables the system `docker.service`, `docker.socket`, and
`containerd.service` at boot, and adds the guest user to the `docker` group.
When system provisioning adds any of the required `kvm`, `libvirt`, or `docker`
groups, it terminates Lima's earlier SSH login so the ControlMaster is
recreated with the updated supplementary groups. The readiness retry starts the
user manager, and the later user provisioner re-enables the rootless Podman
socket before readiness can pass.
With no CLI endpoint or context override, Docker connects to its local
`/var/run/docker.sock`; provisioning does not set a rootless `DOCKER_HOST`
default. Rootless Docker extras and the per-user Docker service are not part of
the supported runtime.

Access to the Docker group or socket is guest-root-equivalent: Docker can expose
or modify data available through the VM's mounts. This grants no host-root
access; the daemon and its privileges remain inside the Lima guest. Build only
trusted Dockerfiles and contexts.

Podman remains a separately supported rootless runtime. Its API socket is
`$XDG_RUNTIME_DIR/podman/podman.sock`; invoking `podman` talks to Podman
directly.
Do not point Docker at that socket or expect Docker to fall back to Podman.
The kind and Minikube validators require an explicit backend and do not fall
back to another runtime. Their Docker paths pin
`DOCKER_HOST=unix:///var/run/docker.sock`, clear Docker context overrides, and
use the Docker preflight rather than requiring exact package versions. Their
Podman paths preserve rootless mode, use Podman's own
`$XDG_RUNTIME_DIR/podman/podman.sock` and independent store, clear inherited
endpoint selectors, and reject a configured default remote connection; kind's
Podman provider invokes the `podman` CLI directly. Neither runtime falls back
to the other. Both kind paths inspect the selected runtime for a cluster-labeled
node after create and verify its removal after delete.
The #319 change replaces the old `validate-kind.sh [runs]`/environment-selector
interface; pass the provider first, such as `lima/validate-kind.sh podman 1`.
Docker and Podman keep separate image, container, and network stores; repull or
explicitly save/load images when moving between runtimes.

Verify both runtimes and their separation with:

```shell
devbox-toolchain-check            # active pins, not Docker RPM versions
devbox-toolchain-check --tool kind --json   # one entry, machine-readable
docker version                    # reports both client and Docker CE server
docker buildx version             # reports the installed Buildx plugin version
rpm -qf /usr/bin/docker /usr/bin/dockerd
systemctl --no-pager status docker.service docker.socket containerd.service
docker info
podman info
```

The readiness probe performs these Docker checks at boot and separately pings
Podman's own socket. The VM test creates, runs, and removes a Docker CE
container, then creates and deletes a kind cluster with Docker while Podman's
service and socket are stopped. For troubleshooting, inspect
`systemctl --no-pager status docker.service docker.socket containerd.service`,
and `sudo journalctl -u docker.service -u containerd.service`,
and the Docker and Podman socket paths; they must remain distinct. Check for
`DOCKER_HOST` or `DOCKER_CONTEXT` overrides if the Docker CLI does not use the
local endpoint.

The strict kind/Minikube driver matrix is tracked in
[#319](https://github.com/JohnStrunk/my-sandbox/issues/319), and Minikube
provisioning is tracked in
[#318](https://github.com/JohnStrunk/my-sandbox/issues/318). Select each
backend explicitly; no case may silently substitute one for another.

### Minikube backends (issues #318 and #319)

Minikube **v1.39.0** is the SHA-256-pinned release for #318. For
Linux/Lima nested-VM use, **KVM2** is the supported driver (Minikube's Linux
documentation calls it the preferred driver); QEMU is not the selected
Minikube VM mode. Provisioning installs
`libvirt-daemon-kvm`, `libvirt-daemon-config-network`, and `libvirt-client`,
enables `virtqemud.socket` and `virtnetworkd.socket`, and adds the guest user to
the `kvm` and `libvirt` groups. `libvirt` membership is effectively
root-equivalent for VM management inside the guest; only the trusted devbox
user is added. It does not grant host privileges, and should be reconsidered
if the guest user's existing sudo access is ever restricted.

Minikube v1.39 KVM2 is supported on x86_64 only and requires `/dev/kvm`, nested
VMX/SVM, `qemu-kvm`, and working system libvirt. Select the intended backend:

```shell
# Run the complete five-path smoke matrix from inside the provisioned VM.
# Tool versions are pinned in lima/tool-versions.json.
lima/validate-kind.sh docker 1       # kind through the guest's rootful Docker CE
lima/validate-kind.sh podman 1       # kind through rootless Podman
lima/validate-minikube.sh docker     # Minikube Docker CE driver
lima/validate-minikube.sh podman     # Minikube rootless Podman driver
TMPDIR=/var/tmp lima/validate-minikube.sh kvm2 # Minikube KVM2 L2 VM
```

Every validator invocation selects exactly one provider/driver; there is no
validator default or fallback. Each validator creates private `KUBECONFIG`
state, waits for a Ready node, runs the pinned BusyBox 1.37.0 image by digest,
deletes the cluster, and checks the selected backend for test-owned resources.
Partial-start failures run the same delete-and-audit cleanup; if a resource
cannot be removed or inspected, the command fails and preserves private state
for diagnosis.
Kind pins the v0.33.0 release image `kindest/node:v1.37.0` by digest;
Minikube explicitly starts Kubernetes v1.37.0. Both match kubectl 1.37.1's
minor version.
The KVM2 validator creates a multi-GiB L2 disk beneath `TMPDIR`. It defaults to
disk-backed `/var/tmp` and refuses a `tmpfs` location such as `/tmp`, which is
bounded and shared with other recursive VM tests.
Docker CE and Podman stay on separate sockets and independent image and
container stores. Docker group/socket access is guest-root-equivalent and can
access VM-mounted data, but is not host-root. Podman smoke rejects a configured
default system connection so its CLI cannot silently select a remote host. KVM2
is additionally verified by observing the profile's
live libvirt domain, proving that Minikube created an L2 VM rather than a
container-backed cluster. Provider-wide default bridge networks are shared
infrastructure, so validators preserve them and audit only resources scoped to
the generated cluster/profile names.

Docker/Podman clusters run as containers in the L1; KVM2 creates an L2 VM and
has additional guest overhead. Minikube test profiles request 2 CPUs and 4
GiB of memory and run sequentially. The Lima L1 is configured for 8 CPUs and
16 GiB; leave enough resources for the L1 and other workloads. The Lima
provisioner applies container-selinux labels to rootless Podman's graphroot;
keep SELinux enforcing. Minikube may log an E1008 cache warning for upstream
issue 8426 before it pulls the KIC base image; the warning is nonfatal, and the
smoke verifies a Ready node and running workload.

The validators reserve `devbox-kind-<provider>-` and
`devbox-minikube-<mode>-` resource prefixes and refuse to start if stale
kind/Minikube containers, volumes, or networks are present (plus libvirt VMs
for KVM2). An interrupted run of the older kind validator may leave resources
under `devbox-kind-validation-`; inspect that legacy prefix before retrying.
Recreate pre-#318 VMs to apply Minikube and libvirt provisioning; until then,
`devbox-toolchain-check` reports Minikube as missing. A normal restart does not
replace the embedded system provisioner.

Changes to embedded provisioning scripts or `lima/devbox.yaml` require
[recreating the VM](#recreating-the-vm). Existing VMs retain a complete Docker
RPM set across normal restarts; recreate to adopt the current floating policy
and resolve the latest Fedora stable metadata. Recreation loses VM-local state.
Rootless Docker data from an older VM is not migrated into the separate rootful
Docker store. Preserve any VM-local Podman images or container data you need
before recreating; host-mounted project/config files are preserved.

The VM keeps `net.ipv4.conf.default.route_localnet=0` to preserve the loopback
routing boundary; a rootless Podman published-port smoke test passed with it
disabled.

After the VM is known-good, protect it against accidental deletion:

```shell
limactl protect devbox
```

`limactl delete --force devbox` alone does not remove this protection; first
run `limactl unprotect devbox`. The explicit `devbox --delete` and
`devbox --recreate` operations do both. They check the original protection
state and attempt to restore protection if deletion fails. A newly recreated
VM is a new instance; protect it with `limactl protect devbox` after it passes
readiness checks if you use that safeguard.

## Recreating the VM

To pick up Fedora package-set changes in `lima/fedora-packages.sh`, template
changes, or embedded provisioning changes, run `devbox --recreate`. An existing
VM rejects a changed live package helper at its next provision/start because
the embedded system provisioner expects the creation-time SHA-256 digest.
It maps the current directory before deleting the configured instance and, if
one exists, unprotects and deletes it with protection rollback on failure. It
then creates a new VM from the active checkout's `lima/devbox.yaml` and waits
for readiness checks. If there is no old instance, it just creates the fresh
one. With a command, it runs that command only after the VM is ready; without
one, it opens the normal shell. Active manifest-only tool pin changes do not
require a recreate; stop and start the VM to apply them. Docker RPM selection
is part of embedded provisioning, so recreate to adopt its current policy.
Host-side data (`~/src`, `~/kb`, and the other mounts) is untouched; only
VM-local state (guest home, VM-local caches, nested Podman storage, and other
guest-local files) is lost. OpenCode's dedicated host state directory,
`~/.local/state/devbox-opencode`, survives recreation. The host's default
`~/.local/state/opencode` is only a read-only, one-time import source:

If the existing VM has OpenCode preferences or prompt history that were
created only in its VM-local state directory, preserve them before deleting
the VM. Stop the OpenCode service, then run this from the checkout on the
host; it copies only safe preference/history files into the dedicated host
directory and excludes registrations, locks, temporary files, and symlinks.
The helper refuses to copy while the managed service is running. Existing L1
files take precedence over the host's initial seed:

```shell
limactl shell devbox -- opencode service stop
./lima/migrate-opencode-state.sh devbox
```

Skip this migration when the VM has no state to preserve. The destination
`~/.local/state/devbox-opencode` is private to this L1 and persists across
`devbox --recreate`, `devbox --delete`, and manual recreation. Provisioning also
links `~/.local/share/opentunnel` to
`~/.host-config/local/state/devbox-opencode/opentunnel` so the OpenTunnel remote
identity survives `devbox --stop`, `devbox --recreate`, and
`devbox --delete`. That subdirectory
inherits the same host-visibility exposure class as the rest of the dedicated
mount. For VMs created after this change, the migration runs at provision
time and no manual step is needed. VMs created before this change embed the
previous provisioning at creation time, so a normal start cannot migrate
anything; run a one-time in-guest rescue before the first
`devbox --recreate` after upgrading:

```shell
# From the checkout on the host. Moves the contents of a VM-local
# ~/.local/share/opentunnel into the persistent mount and re-creates the
# symlink. Safe to re-run.
# Stop the OpenCode service first if it is running, like the OpenCode state
# migration above.
limactl shell devbox -- opencode service stop
limactl shell devbox -- bash -s < lima/persist-opentunnel-state.sh
```

Skip the rescue when the VM never paired remotely, or when the identity is
already persistent (`limactl shell devbox -- readlink
~/.local/share/opentunnel` prints the persistent target). Recreating without
the rescue loses a still-VM-local identity and forces a fresh pairing.

Run `devbox --recreate` from the active checkout to perform the replacement
with the correct template, protection handling, workdir validation, and
readiness checks. After the new instance is ready, restore deletion protection
with `limactl protect devbox` if you use that safeguard.

## Shared vs VM-local state

The [mount decision matrix](mount-policy.md) records each mount's consumers,
access mode, and L1/L2 policy. Use `~/kb` as the canonical knowledge-base path
in guest shells and file searches; the repository does not provide a
checkout-relative `knowledge-base/` symlink.

| Path | Shared? | Notes |
| --- | --- | --- |
| `~/src` | 9p, RW (virtiofs blocked: #317 gid mapping) | Same-path projects root and worktrees; its guest-side parent is accessible only to the guest UID |
| `<repo>/.venv` | 9p, RW (virtiofs blocked: #317 gid mapping) | Under `~/src`; venv caveat below |
| `~/kb` | 9p, RW (virtiofs blocked: #317 gid mapping) | Mounted at `~/.host-config/kb`; a same-path alias preserves absolute worktree pointers |
| Host `~/.agents` → guest `~/.host-config/agents` | 9p, RO | Root-owned parent grants traversal only to guest UID; VM-owned skills win in guest-local `~/.agents` |
| `~/.config/opencode` | 9p, RW (virtiofs blocked: #317 gid mapping) | Mounted under `~/.host-config/config/opencode`, linked into guest config |
| `~/.local/share/opencode` | 9p, RW (virtiofs blocked: #317 gid mapping) | Mounted under `~/.host-config/local/share/opencode`; the L1 service is the single writer, and the host must not write it (convention, not enforced by the mount; manual log removal is the only host write). See "Session-data sharing policy (#287)" and "Miro MCP OAuth credential (#558)" in `mount-policy.md` |
| Host `~/.local/state/opencode` | 9p, RO | Trusted L1 can read the source; only allowlisted preferences/history are copied. Registrations, locks, temp files, symlinks, and unknown files are not imported |
| Host `~/.local/state/devbox-opencode` → guest `~/.local/state/opencode` | 9p, RW | Dedicated L1 state, mode `0700`; preserves model favorites, TUI settings/history, and the L1 service registration across recreation without sharing the host's active registration. Also backs `~/.local/share/opentunnel` via symlink to `~/.host-config/local/state/devbox-opencode/opentunnel` so the OpenTunnel remote identity survives `devbox --stop`, `devbox --recreate`, and `devbox --delete` with the same host-visibility exposure class |
| `~/.config/gh` | 9p, RW (virtiofs blocked: #317 gid mapping) | Host credentials, protected from package builder |
| `~/.config/gcloud` | 9p, RW (virtiofs blocked: #317 gid mapping) | gcloud ADC/config, protected from package builder |
| `~/.config/acli` | 9p, RW (virtiofs blocked: #317 gid mapping) | Atlassian CLI config, protected from package builder |
| `~/.config/gws` | 9p, RW (virtiofs blocked: #317 gid mapping) | Google Workspace CLI config, protected from package builder |
| Host `~/.coderabbit` → guest `~/.coderabbit` | 9p, RW | Mounted at `~/.host-config/coderabbit`; CodeRabbit user config/auth is protected from the package builder and is not mounted in nested L2s |
| `/var/lib/devbox-toolbuilder` | VM-local | npm/uv/Rust installs, Playwright browser, Semble model; guest can use installed binaries but cannot modify packages |
| `~/.cache/{go,uv,semble/index}` | VM-local | Guest-writable Go, uv, and Semble index caches |
| `/usr/local/node` | VM-local | Manifest-pinned Node.js and npm runtime |
| `~/.cargo` | VM-local | Guest-local Cargo cache; Rust toolchain is read from builder install |
| `~/.krew` | VM-local | Guest-user-owned Krew manager, plugin binaries, and index store |
| `~/.local/state/devbox-toolchain` | VM-local | The Source MCP server virtualenv |
| `~/.local/share/devbox-toolchain` | VM-local | Provisioning metadata and fingerprints |
| `~/.gitconfig` | VM-local | Git identity, HTTPS rewrite |
| `/tmp/opencode` | VM-local | `root:root` `01777` scratch; tasks `0700` |

### Temporary task scratch

`/tmp/opencode` is a guest-local, disposable scratch parent. Its root-owned
`01777` mode lets the guest and isolated toolbuilder create separate entries;
the sticky bit prevents one account from removing or renaming entries owned by
the other. Provisioning normalizes the parent directory's owner and mode without
changing existing children. Keep each task directory private:

```shell
task_dir="$(mktemp -d /tmp/opencode/task.XXXXXXXX)"
chmod 0700 "$task_dir"
```

Entry names are visible to local accounts, and mode `0700` does not isolate
concurrent processes running as the same guest user. Keep sensitive data out of
directory names and do not treat task directories as a cross-session boundary.

This path is not host-mounted or persistent. Treat its contents as temporary;
do not put project files, caches, or other data there that must survive VM
cleanup or recreation.

OpenCode's state directory combines TUI/model/history data with the
single-owner service registration, so those files cannot be mounted
independently. Provisioning seeds the dedicated L1 host directory once from
an explicit allowlist of preference/history files in the read-only host state
mount and never overwrites existing L1 data. The trusted L1 user can read the
source mount, including the host's live service registration, but that file is
not copied. The seed is one-way; later host preference changes do not flow
into L1, and L1 state is not shared with nested L2s. Remove
`~/.local/state/devbox-opencode` only when intentionally clearing that
persistent L1 OpenCode state. The complete policy and validation limits are in
[`mount-policy.md`](mount-policy.md).

The default deployment uses one L1 per host home. `DEVBOX_LIMA_INSTANCE`
changes the Lima instance name but does not namespace the persistent state
directory; do not run multiple L1 instances concurrently from the same host
home.

The production/default template remains on 9p until a supported physical host
passes the direct host-to-VM mixed-write check (#317). The #268 benchmark
recommends virtiofs for the full Linux/QEMU template after that check passes.
The recorded "virtiofsd could not start" startup failure has a narrower root
cause: the Rust `virtiofsd` rejects a shared directory whose final path
component is a symlink (`BindMountSharedDir` EINVAL before QEMU starts), and
the L1's `~/src` and other linked shared paths are symlinks. Resolve each
host mount location (`readlink -f`) before `limactl create`/`start`, or keep
mount locations as real directories, when creating a virtiofs VM; 9p
tolerates symlinked locations. The guest write failure on the physical host is
attributed to a virtiofsd gid-mapping limit: virtiofsd uses its default
namespace sandbox, which maps only the host user identity, while Lima sets only
the guest uid and has no gid field. The physical boundary was not re-run in
this validation. The decision is to keep 9p until Lima supports gid mapping or
passes the translate flags. [`mount-policy.md`](mount-policy.md) records the
full constraint, the evidence, and the tested workarounds. The command below
runs the #287 disposable SQLite probe with an opt-in mount type; it is not the
full #268 mixed-write benchmark.

Run it on the physical/outer Linux host with Lima/QEMU. Do not run it inside
the devbox L1, where it starts a nested L2 and tests a nested boundary instead
of the physical-host-to-L1 filesystem boundary. The recorded physical-host
attempt failed with `EINVAL` on guest creates before the SQLite probe, because
the host user's gid differed from the guest image default gid. The probe is not
expected to pass until Lima supports gid mapping or passes the translate flags.
Use either invocation:

```shell
DEVBOX_VM_TEST_MOUNT_TYPE=virtiofs scripts/run-vm-ci.sh vm
```

or an optional sanitized-wrapper invocation:

```shell
DEVBOX_VM_TEST_MOUNT_TYPE=virtiofs \
  scripts/sanitized-test.sh -- scripts/run-vm-ci.sh vm
```

This runner-only override applies to the disposable `vm` tier, not the normal
`devbox` launcher. Linux/QEMU virtiofs requires the Rust `virtiofsd`; the
QEMU-packaged `qemu-virtiofsd` is not sufficient. Startup failure is fatal and
never falls back to 9p. `run-vm-ci.sh` validates this non-secret runner control
and unsets it before child/guest commands. The sanitizer preserves it when
wrapping the runner, including a set-empty value.

The override is passed only to the first `limactl start`, when the disposable
instance is created; that create-time mount choice persists when the SQLite
probe stops and restarts the same instance. With the variable unset, the
temporary VM uses the template's 9p default and the runner does not assert a
type (the template test pins 9p). A set-empty value is rejected; only exact
`9p` and `virtiofs` values are accepted, and the `recursive` tier rejects any
set override. For an explicit override, runner output logs the requested type
at VM creation, then records both `requested` and `effective` types after the
first start and after the probe's stop/restart. It queries `findmnt` for the
L1's `~/.local/share/opencode` filesystem type and fails unless it exactly
matches the request. None of this changes `lima/devbox.yaml`, the
production/default mount type, or the CI workflow default.

The guest home directory itself is VM-local (Lima's default
`/home/<user>.guest`); `provision-user.sh` symlinks the shared paths into
it. `$HOME` is never mounted wholesale.

### `.venv` lives on the shared mount

`uv sync` creates `<repo>/.venv` inside the checkout, and checkouts
(including `.worktrees/`) live under the shared `~/src` mount — so a
`.venv` is shared state, not VM-local storage. A virtual environment is
bound to the interpreter and uv cache that built it, and the host and
the guest are different systems, so one `.venv` must not be used from
both sides (the host-side `uv` and the VM-side `uv` will fight over it
and can corrupt it). Pick one side per checkout:

- Use a given checkout from the host **or** from the VM, not both.
- **VM default:** keep the environment off the shared tree with
  `UV_PROJECT_ENVIRONMENT`. Use a unique VM-local path per checkout or
  worktree (the guest home is not mounted):

  ```shell
  export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/my-sandbox-issue269"
  uv sync --extra test
  ./scripts/sanitized-test.sh --guest-vm --vm-lock -- \
    env UV_PROJECT_ENVIRONMENT="$UV_PROJECT_ENVIRONMENT" \
    ./scripts/run-unit-tests.sh
  ```

  See [test-runtime.md](../docs/test-runtime.md) for measured runtime/resource
  baselines and the shared-VM concurrency model.

  Issue #269 validation on 2026-09-29 passed all 317 unit tests with both
  placements. The shared 9p run took 165.73s; its cache/resource conditions
  were not controlled. The VM-local warm-cache run took 99.49s. The initial
  shared install also fell back from hardlinks to copies. These timings are
  indicative rather than a controlled benchmark, but support the VM-local
  default. The test checkout itself remains on the shared mount.

### OpenCode data-sharing checkpoint (#269)

On 2026-09-29, one isolated OpenCode 2.0.16 service demonstrated CLI/API
visibility of sessions from two project directories under `~/src`;
`opencode session list` in each project showed its session, and the session
metadata API returned the corresponding project location. Conversation
resume was not tested. A separate 10-minute soak used two test services with
VM-local state directories and one disposable shared 9p data directory: they
created 465 and 518 sessions, saw each other's project sessions, and the
database passed `PRAGMA integrity_check` with no SQLite lock/corruption or
service-registration replacement errors. No production session data was used.

This is guest-to-guest evidence only; it does **not** prove host-to-VM
filesystem coherency for OpenCode's production SQLite data. The issue #287
fresh-VM `vm` tier runs a bounded SQLite probe before the VM suite, alongside a
bidirectional file-visibility smoke. It uses a uniquely named test-only WAL
database in the disposable host data directory. On a passing contention check,
the runner stops L1, copies the database and optional WAL into a private
host-only snapshot, and checks exact rows plus `PRAGMA integrity_check` from
both sides.

The 2026-10-02 outer-host run with the default 9p mount failed because the host
held `BEGIN IMMEDIATE` while L1's competing `BEGIN IMMEDIATE` succeeded. The
helper rolled back that unexpected L1 transaction before any additional writes.
No production data was used, and the exact lock-versus-WAL/SHM mechanism remains
unknown. Concurrent host/L1 WAL writers must not be treated as safe or
validated on this 9p stack; the SQLite assertion remains enabled. GitHub's VM
tier was skipped because `/dev/kvm` was unavailable, and CI has no physical-host
integration job for this boundary.

John's manual CodeBurn observation was that a completed L1 session appeared in
CodeBurn on the physical host. That confirms basic completed-session
visibility only; it was not concurrent-read testing, does not automate
CodeBurn's session parsing, and does not prove production SQLite integrity.
Issue #287 is decided: the session-data mount stays shared and writable,
the L1 `devbox opencode` service is the single writer, and the host treats
the directory as read-only at all times. The rule, its evidence, and its
limits are recorded in the "Session-data sharing policy (#287)" section
of [`mount-policy.md`](mount-policy.md). Keep the session-data mount
unchanged and do not generalize these disposable checks to production
sessions or other filesystems/mount configurations. The full template now
provisions Semble and its VM-local model cache. TUI session-switching UX and
model-backed conversation resume remain to be validated in the later
integration work.

## What is inside

- **Fedora 44** cloud image, digest-pinned (x86_64 and aarch64).
- **qemu/KVM**, `nestedVirtualization: true`, default `cpuType` (host),
  8 CPUs / 16 GiB RAM / 100 GiB sparse disk.
- **Rootless Podman prerequisites**: Lima's boot scripts provide static
  `/etc/subuid` and `/etc/subgid` ranges (65,536 IDs), cgroup-v2 delegation,
  and linger.
- **Rootful Docker CE and rootless Podman**: under the current manifest, new and
  recreated VMs install the latest DNF-compatible Docker CE, CLI,
  `containerd.io`, and Buildx RPM set by unversioned DNF5 package names from the
  official signature-checked Fedora repository. Provisioning enables system
  `docker.service`, `docker.socket`, and `containerd.service` at boot, and adds
  the guest user to the `docker` group.
  Docker uses `/var/run/docker.sock` by default. Podman/netavark remains
  independently available with its own rootless API socket, store, and bridge
  configuration; neither runtime aliases or falls back to the other.
- **Manifest-pinned tools**: OpenCode, CodeRabbit CLI, Go + `devbox-go`,
  `golangci-lint`, `gocyclo`, manifest-pinned `actionlint` and `yamllint`, uv,
  Rust, Ruby, Node/npm, Playwright CLI + bundled Chromium, ast-grep + its
  skills, Semble + prefetched model, Repomix, Hadolint, markdownlint-cli2,
  pre-commit, acli, Google Workspace CLI, Antigravity CLI, Mermaid CLI
  (`mmdc`, reusing the Playwright Chromium for rendering), kind,
  Minikube v1.39.0, kubectl, Krew v0.5.0, Helm, and Pipenv. Assets declaring
  SHA-256 integrity are verified before installation; version-only tools have
  no manifest-level digest check. Direct downloads are fetched over HTTPS at
  their exact pinned versions, and packages are installed at their pinned
  versions.
- **Operator profile**: Fedora-provided C/C++ toolchain (`gcc`, `g++`, `make`,
  `cmake`, `gdb`, `ninja`, and `pkg-config`), plus kind, Minikube v1.39.0,
  kubectl, Helm, Python/pip, and Pipenv.
- **Additional CLIs/utilities**: `gh`, `glab`, `gcloud`, `gws`, ShellCheck,
  `tokei`, `just`, `difft`, `hyperfine`, `fd`, `file`, `diff`, and `patch`.
- **Red Hat internal TLS trust**: three CA roots are SHA-256 pinned in the
  manifest and embedded provisioner, then installed into the VM trust store
  for system tools, Node.js, and The Source.
- **Nested VMs**: pinned `limactl` plus `qemu-kvm`, `qemu-img`,
  `edk2-ovmf`, and the Rust `virtiofsd` inside the guest.
- Git configured for GitHub over HTTPS (SSH remotes rewritten, `gh` as
  the credential helper), identity seeded once from the host.

Every actively manifest-pinned tool has a `lima` consumer in
`lima/tool-versions.json`. Provisioning reads active versions and integrity
policies at runtime; `scripts/validate_tool_versions.py` ensures the scripts
consume each active Lima tool, and `lima/check_toolchain.py` verifies installed
versions.

### Tool artifact integrity

The manifest assigns active downloads and skills an `integrity` policy of
`sha256` or `version-only`. The Docker RPM records remain as legacy version
metadata with `consumers.lima: false`; their values do not pin current installs,
and Renovate updates for these records are disabled. The pre-#412 rollback
behavior is described in the Docker section above. Under current policy, new
or recreated VMs resolve the latest DNF-compatible Docker RPM set from Fedora
stable. DNF verifies repository metadata and package signatures against the
pinned Docker key.

Ruby 4.0.10 is installed from Fedora 44's version-qualified RPM in the `updates`
repository, not the GA `fedora` repository. Fedora's `fedora-repos-archive`
package provides the official `updates-archive` repository for previously
stable Fedora packages. After installation, this repo remains enabled VM-wide
with cost `10000` and `skip_if_unavailable=True`, so the active `fedora` and
`updates` repos are preferred. The archive repo config sets `gpgcheck=1`, and
DNF's RPM GPG signature verification remains enabled. During system
provisioning, a DNF preflight checks whether the manifest pin can be resolved.
If the exact version is no longer in active `fedora`/`updates` metadata, it can
be resolved from the previously-stable archive; if no matching RPM is available
in enabled Fedora metadata, provisioning fails early with guidance to choose a
Fedora-published stable version. The post-install check requires Ruby's version
to match the manifest. Renovate updates remain disabled because its Ruby
datasource follows upstream releases, not Fedora package availability; update
the pin manually only to a version Fedora has published as stable. The
toolchain checker also verifies the pinned runtime version.

Checksum-managed releases are
**actionlint**, **Hadolint**, **golangci-lint**, **uv**, **Antigravity CLI**,
**limactl**, **kind**, **Minikube**, **Krew**,
the **ast-grep release binaries**, and **acli**.
Each has separate amd64 and arm64 records; their exact upstream versions and
SHA-256 values are verified before installation. `gocyclo` is built from its
pinned Go module tag with `go install`; Go's module checksum database verifies
the downloaded module. The top-level
`version` remains the provisioning alias, and the validator requires both
artifact versions to normalize to it. The ast-grep agent-skill archive is also
verified against its pinned commit's SHA-256.

The CodeRabbit CLI is installed into the isolated toolbuilder home with the
exact `coderabbit_cli` manifest version. Its official Linux installer verifies
the vendor-signed release checksum manifest before extracting the binary. The
host's `~/.coderabbit` configuration is mounted separately for the trusted L1
and remains inaccessible to the installer and nested L2s.

The v1 direct-download exceptions are **Node**, **Go**, **rustup**, **Helm**,
and **kubectl**. They retain exact HTTPS version or commit pins but are
intentionally **not SHA-256-verified**. Other npm, Python, and pre-commit
package pins also use `version-only` because the manifest does not carry their
artifact digests. Go retains Renovate's timestamped `golang-version` datasource
and the global 10-day release-age gate. Although go.dev's JSON feed publishes
Linux hashes, it lacks timestamps to join to the version datasource, so Go is
version-only in v1. acli uses Atlassian's official Homebrew formula for its
version and both architecture digests. Its feeds have no release timestamps,
so a scoped `timestamp-optional` rule lets the acli group update without the
global 10-day wait. Other dependencies keep that gate unchanged.

Version-only direct downloads rely on HTTPS and the VM trust store, which
includes the repository's internal Red Hat CA roots as well as public roots;
those internal CAs are part of the TLS integrity boundary for these pins.

The Renovate configuration gives each GitHub release architecture a separate
`github-release-attachments` dependency. For acli, it uses a separate custom
datasource per architecture to extract the Linux download URL's version and
following SHA-256 line from the official formula. Each checksum group requires
three updates, so Renovate waits for the version alias and both architectures
before opening a PR. Offline regression tests cover the regex replacement,
release-attachment mapping, configured acli JSONata transforms against a formula
fixture, and provenance verification. Only a real Mend-hosted Renovate run can
prove the hosted bot creates both architecture updates in one PR.

## Deviations from the issue text

- **gcloud ADC**: the issue asks to mount the ADC _file_; Lima only
  mounts directories, so `~/.config/gcloud` (the parent) is mounted.
  Same credential passthrough.
- **Rootless Podman base**: the issue lists static subuid/subgid, cgroup
  delegation, and linger as provisioning work. Lima's own per-boot
  script (20-rootless-base.sh) already provides all three before
  provisioning runs, so the scripts here do not duplicate them; the
  readiness probe verifies them instead.
- **Guest home**: the guest home stays at Lima's default
  `/home/<user>.guest` rather than `/home/<user>`. Cloud-init creates
  mount points (and their parents) before creating the user, so pointing
  the guest home at a mount-point parent would break `useradd -m`
  (skeleton + ownership). Same-path semantics are preserved with
  symlinks instead.

The completed directory-sharing evaluation and conditional virtiofs
recommendation from
[issue #268](https://github.com/JohnStrunk/my-sandbox/issues/268)
are recorded in
[directory-sharing-benchmark.md](directory-sharing-benchmark.md).

## Fedora container preflight

For faster package and provisioning iteration without KVM, run the shared
Fedora 46 container preflight from the repository root:

```shell
./scripts/fedora-preflight.sh
```

It builds the image with BuildKit and reuses local layers for unchanged
inputs; CI builds the same `lima/fedora-preflight.Containerfile` image with the
GitHub Actions BuildKit cache. The image entry point always refreshes DNF
metadata and re-resolves the exact package pins, even when the cached image
already has the packages installed. Set `FEDORA_PREFLIGHT_IMAGE` to override
the default `my-sandbox-fedora-preflight:local` tag.

The setup layers install the shared non-VM Fedora package set, the
manifest-pinned Ruby RPM, and representative manifest-pinned release tools
(hadolint, uv, and kind). The runtime layer verifies the installed versions.
The preflight does not start a VM, systemd, KVM, mounts, or the full Lima
provisioner, so it cannot validate Lima boot, mounts, readiness, or nested
virtualization.

## Acceptance checklist

For VM-affecting changes (the Lima template, provisioning scripts, shared
package sets, or manifest pins), container preflight success is not enough.
Provision a fresh L2 from the active checkout, wait for provisioning and
readiness to complete, and confirm it responds with
`limactl shell <instance> -- echo hello` before completing the checklist.

After the one-time `limactl start` succeeds and the readiness probe
passes, verify from inside the VM (opened with
`~/src/my-sandbox/lima/devbox-shell`):

- [ ] VM-affecting changes passed the fresh-L2 provisioning, readiness, and
      `limactl shell <instance> -- echo hello` check above.
- [ ] `cd ~/src/my-sandbox && git status` sees the host checkout.
- [ ] `devbox-toolchain-check` reports active manifest pins and
      operator tools, including the C/C++ commands; `make --version`,
      `kind version`, `kubectl version --client`, `helm version`, and
      `pipenv --version` all succeed.
- [ ] `devbox-toolchain-check --tool <name>` checks one entry and accepts
      the manifest and command names; `--json` prints one machine-readable
      object; `env -i PATH=/usr/local/bin:/usr/bin
      devbox-toolchain-check --tool golangci-lint` succeeds.
- [ ] Compile and link minimal C and C++ programs with `gcc`/`g++`, then build
      both with CMake using Unix Makefiles and Ninja. From inside the VM:

  ```shell
  (
    set -eu
    for tool in gcc g++ make cmake gdb ninja pkg-config; do
      "$tool" --version >/dev/null
    done
    tmp="$(mktemp -d)"
    trap 'rm -rf -- "${tmp:?}"' EXIT
    src="$tmp/src"
    mkdir -p "$src"
    printf '%s\n' 'int main(void) { return 0; }' >"$src/main.c"
    printf '%s\n' 'int main() { return 0; }' >"$src/main.cpp"
    printf '%s\n' \
      'cmake_minimum_required(VERSION 3.16)' \
      'project(devbox_cpp_smoke LANGUAGES C CXX)' \
      'add_executable(c-smoke main.c)' \
      'add_executable(cxx-smoke main.cpp)' >"$src/CMakeLists.txt"
    gcc -g "$src/main.c" -o "$tmp/c-smoke"
    gdb --batch --nx --return-child-result -ex run --args "$tmp/c-smoke"
    g++ "$src/main.cpp" -o "$tmp/cxx-smoke"
    "$tmp/c-smoke"
    "$tmp/cxx-smoke"
    CC=gcc CXX=g++ cmake -S "$src" -B "$tmp/build-make" -G "Unix Makefiles"
    cmake --build "$tmp/build-make"
    CC=gcc CXX=g++ cmake -S "$src" -B "$tmp/build-ninja" -G Ninja
    cmake --build "$tmp/build-ninja"
  )
  ```

- [ ] From the provisioned VM, all five explicit backend invocations complete:
      `lima/validate-kind.sh docker 1`, `lima/validate-kind.sh podman 1`,
      `lima/validate-minikube.sh {docker,podman}`, and
      `TMPDIR=/var/tmp lima/validate-minikube.sh kvm2`. Each proves the
      runtime or libvirt domain that created its cluster, waits for Ready,
      runs BusyBox, deletes the cluster, and verifies resource cleanup.
- [ ] Docker preflight/readiness validates the four RPM names and architecture,
      repository/signing-key policy, and rootful API health; `docker version`
      reports the client and server, and the smoke passes while Podman's
      service/socket are stopped.
- [ ] `~/.agents/skills/devbox-tools/SKILL.md`, the `miro` skill, and the
      ast-grep skills are present; VM-owned files take precedence at those
      skill names.
- [ ] `HF_HOME` and `SEMBLE_CACHE_LOCATION` point under the VM-local cache,
      and Playwright's bundled Chromium launches without another download.
- [ ] Updating a tool version in the shared manifest and restarting the VM
      changes the stored fingerprint and applies the new version without a
      VM rebuild.
- [ ] Create a worktree and set `UV_PROJECT_ENVIRONMENT` to a unique
       VM-local path before `uv sync --extra test`; run the sanitized unit
       runner through `scripts/sanitized-test.sh --guest-vm --vm-lock` — tests
       pass. Do not reuse that checkout's venv from the host (see the venv
       caveat above).
- [ ] Commit and push via `gh`/git from inside the VM.
- [ ] Edits made in the VM are visible on the host, owned by your uid.
- [ ] `~/kb/kbase.py sync` round-trips (knowledge base usable).
- [ ] From the host, `cd ~/src/my-sandbox && devbox opencode` starts a
      session using the generated runtime overlay; the background service
      persists across project sessions. Do not start it with bare `opencode`
      from a VM shell.
- [ ] Nested virtualization: start a small throwaway L2 VM
      (for example `limactl start template://alpine`), confirm it boots,
      then `limactl delete` it.
- [ ] `limactl stop devbox && limactl start devbox` — everything above
      still works.
