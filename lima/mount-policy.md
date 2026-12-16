# Lima mount policy

This is the decision matrix for the default L1 devbox and nested L2 test/dev
VMs. The L1 is a trusted, single-user workspace. Third-party package builds
run as a separate account and cannot traverse its protected host mounts. L2s
are disposable test environments: they receive only the inputs needed by a
test, never the L1's credentials, CodeRabbit configuration, OpenCode data, or
state. **Neither policy mounts all of `$HOME`.**

## Mount decision matrix

| Host path | L1 destination / access | Consumers and decision | L2 policy |
| --- | --- | --- | --- |
| `~/src` | Same absolute path, RW | Keep. Projects and worktrees need same-path absolute `.git` pointers; the host launcher also resolves the caller's work directory here. Parent ACL limits access to the guest UID. | Never stack the live L1 source tree. Tests stage task-local checkout snapshots. The manual smoke mounts its copy read-only; `run-vm-ci.sh` may mount its disposable copy writable for tests that modify it. |
| `~/kb` | `~/.host-config/kb`, RW; `~/kb` and the `KbPath` absolute alias point to it | Keep. `kbase.py` and notes are updated from the VM, and KB worktree `.git` pointers use the host absolute path. The canonical shell/file-search path is `~/kb`; the repository does not provide a `knowledge-base/` symlink. Readiness checks the alias and a readable `kbase.py`. | The real L1 KB is not mounted; full-provisioning smokes may mount only the task-local sentinel described below. |
| `~/.agents` | `~/.host-config/agents`, RO | Keep. Host skills are inputs to the guest-local skill overlay. The package-builder account cannot traverse `.host-config`. | Not mounted; L2 tests use only explicitly staged test inputs. |
| `~/.config/opencode` | `~/.host-config/config/opencode`, RW | Keep. Contains shared OpenCode configuration, provider authentication, agents, commands, plugins, and settings. | Not mounted. No host provider/config secrets in test VMs. |
| `~/.local/share/opencode` | `~/.host-config/local/share/opencode`, RW | Keep. Contains the session database and snapshots used for host-visible session history and CodeBurn usage metrics, and it also holds MCP OAuth credentials. The L1 service is the single writer, and the host is read-only at all times (convention, not enforced by the mount). See "Session-data sharing policy (#287)" and "Miro MCP OAuth credential (#558)" below. | Real L1 data is not mounted. Ordinary L2 tests keep data on the VM-local disk; full-provisioning smokes use a disposable temporary source. |
| `~/.local/state/opencode` | `~/.host-config/local/state/opencode-seed`, RO | Keep only as a one-time import source for existing host preferences/history. The trusted L1 user can read the source, including its service registration; only the explicit preference/history allowlist is copied, so registrations, locks, temp files, symlinks, and unrecognized future files are not imported. | Real L1 state is not mounted; a full-provisioning smoke uses only a disposable temporary seed source. |
| `~/.local/state/devbox-opencode` | `~/.host-config/local/state/devbox-opencode`, RW, mode `0700` | Keep. This dedicated host-backed directory is the L1's persistent `~/.local/state/opencode` target. It preserves L1 model favorites, TUI settings, prompt history, and its own service registration across VM recreation without sharing the host's default registration. The one-time host seed does not continuously sync back to the host default state directory. It also holds the persistent OpenTunnel remote identity in its `opentunnel` subdirectory (linked from `~/.local/share/opentunnel`). | Real L1 state is not mounted. Ordinary L2s keep independent VM-local state; a full-provisioning smoke uses disposable temporary state. The recursive test starts two actual OpenCode services concurrently and checks that both registrations remain stable. |
| `~/.config/gh` | `~/.host-config/config/gh`, RW | Keep. Authenticated `gh` is the canonical GitHub interface inside the VM. | Not mounted. |
| `~/.config/gcloud` | `~/.host-config/config/gcloud`, RW | Keep. Required by the installed Google Cloud tooling; includes ADC config. | Not mounted. |
| `~/.config/acli` | `~/.host-config/config/acli`, RW | Keep. Required by the installed Atlassian CLI. | Not mounted. |
| `~/.config/gws` | `~/.host-config/config/gws`, RW | Keep. Required by the installed Google Workspace CLI. | Not mounted. |
| `~/.coderabbit` | `~/.host-config/coderabbit`, RW; linked at `~/.coderabbit` | Keep. Supplies the CodeRabbit CLI's user configuration and authentication to the trusted L1. The root-owned `.host-config` parent prevents access by the isolated package builder. | Not mounted. Nested L2s receive no CodeRabbit config or host credentials. |

In the L2 column, “Not mounted” means the L1's real source is not mounted. A
full-provisioning smoke is the exception: the standard readiness probe needs
the template's mountpoints, which are backed by isolated task-local sources as
described below, never by the L1's actual config or credential paths.

For a full-provisioning L2 smoke, Lima requires the template's host-side mount
sources (`~/...` locations) to exist under an isolated, disposable `HOME`; Lima
creates the guest targets. Config sources stay empty. Credential sources stay
empty unless an independently minted task-scoped credential or synthetic
fixture is required; never copy L1 credential material. Remove the source and
revoke the task-scoped credential after the check. OpenCode state must be
disposable.
The manual smoke's task-local checkout snapshot is mounted read-only.
`run-vm-ci.sh` and the fresh-VM conftest fixture may use a writable disposable
copy for tests that modify it. The KB source contains only a minimal
`kbase.py` sentinel needed by readiness. Keep all other config/credential
sources empty. Never point these mounts at the L1's real `~/src`, `~/kb`,
`~/.host-config`, or OpenCode state.

The paths below remain L1-local and are not host mounts: the toolbuilder and
its package caches, `~/.cache/{go,uv,semble}`, `~/.cargo`,
`~/.local/share/devbox-toolchain`, and `~/.local/state/devbox-toolchain`.
Worktree Python environments should use a unique VM-local
`UV_PROJECT_ENVIRONMENT` rather than the shared checkout.

The persistent `~/.local/state/devbox-opencode` mount is for the repository's
single L1 instance per host home. `DEVBOX_LIMA_INSTANCE` changes the Lima name,
not the backing state directory; do not run multiple L1 instances concurrently
with the same host home. Disposable L2 VMs do not receive the L1's persistent
state mount; a full-provisioning smoke uses the disposable temporary state
described above. The persistent OpenTunnel identity inside this mount shares
that single-L1 scope and is never mounted in L2 VMs.

## OpenCode state lifecycle

OpenCode v2 derives a single state root from `XDG_STATE_HOME` and keeps both
the service registration and TUI/model/history state below
`~/.local/state/opencode`. Those files cannot be mounted independently: the
service registration must be single-owner, while user preferences must survive
recreating the VM. The L1 therefore links that standard path to its own
host-backed `~/.local/state/devbox-opencode` directory. It imports files once
from an explicit allowlist: `model.json`, `session.json`,
`prompt-history.jsonl`, `prompt-stash.jsonl`, `kv.json`, `tui.json`,
`frecency.jsonl`,
`latest/tui/tabs.json`, and `latest/tui/plugin.*.json`. Service registrations,
locks, temp files, symlinks, and unrecognized files are never imported.
Existing L1 files are never overwritten and a marker prevents later boots from
reseeding. The state directory is mode
`0700`; the persistent state mount is behind the protected `.host-config`
parent and is not available to the package builder.

The seed is intentionally one-way. When the host's regular OpenCode process
runs while the L1 service is stopped, edits made later by that process do
not overwrite the L1's preferences. L1 service registrations are not shared
with that process. The separately mounted data
directory remains the shared location for OpenCode sessions. The dedicated
`~/.local/state/devbox-opencode` directory persists across `devbox --recreate`,
`devbox --delete`, and manual Lima recreation; remove that exact directory only
when intentionally clearing the L1's persisted OpenCode preferences/history.

## OpenTunnel remote identity persistence (#594)

`opencode pair --remote` stores the OpenTunnel remote identity in
`~/.local/share/opentunnel`. Previously, that directory lived only on the
VM-local disk. Running `devbox --recreate` destroyed the identity and orphaned
the tunnel. The service password persisted in `~/.config/opencode/service.json`,
so the pairing stayed valid; only the route hostname changed after recreation.

The L1 now stores this identity in
`~/.host-config/local/state/devbox-opencode/opentunnel` at mode `0700`. The
dedicated L1-only host mount (`~/.local/state/devbox-opencode` on the host)
backs that path. Guest `~/.local/share/opentunnel` is a symlink to
`~/.host-config/local/state/devbox-opencode/opentunnel`. The identity survives
`devbox --stop`, `devbox --recreate`, and `devbox --delete` because it lives on
the host-backed directory; provisioning creates the symlink at every start
when it is missing.

Because the target directory is on the host mount, the host mount owner can
read its files. Those files include the tunnel token, ECDSA P-256 private key,
and certificate chain. This is the same host-visibility exposure class as
existing OpenCode host-visible secrets. The root-owned `.host-config` parent
and mode `0700` directory still block the isolated package builder and other
tooling from reading the identity.

Nested L2 VMs never receive the dedicated L1 state mount. Ordinary L2s keep
VM-local state, and full-provisioning L2 smokes receive only a disposable
temporary state mount. Provisioning never shares the L1 OpenTunnel identity
with L2 VMs.

If a VM-local `~/.local/share/opentunnel` directory exists at provision time
and the persistent target is empty, provisioning moves its contents into
`~/.host-config/local/state/devbox-opencode/opentunnel`. This one-way migration
includes `pending.json` for in-flight issuance. Provisioning then removes the
emptied VM-local directory, creates the symlink at `~/.local/share/opentunnel`,
and asserts that the link text equals the target. It also creates and asserts
the symlink the same way when no VM-local directory exists. When the
persistent target is not empty and a VM-local directory still exists,
provisioning does not overwrite either side and fails closed instead. When
`~/.local/share/opentunnel` already points at the target, provisioning changes
nothing and succeeds.

If `XDG_DATA_HOME` is set in the guest, the OpenTunnel client stores its state
there instead; the symlink and the migration cover only the default
`~/.local/share/opentunnel` location.

The migration runs at provision time, inside the guest. VMs created after
this change embed the new provisioning, so provisioning migrates at every
start. VMs created before this change embed the previous provisioning at
creation time, so those VMs cannot migrate anything on a normal start. A
one-time in-guest rescue (`limactl shell devbox -- bash -s <
lima/persist-opentunnel-state.sh`, from the checkout on the host; stop the
OpenCode service first if it is running) must run
before the first `devbox --recreate`. A recreate deletes the old VM first;
any VM-local identity that is not migrated or rescued beforehand is lost.

Prior VM recreations already destroyed older VM-local OpenTunnel identities.
Those older identities cannot be recovered.

## Miro MCP OAuth credential (#558)

OpenCode v2 stores MCP OAuth credentials in
`~/.local/share/opencode/opencode.db` in table `credential`. The Miro row uses
label `miro` and an integration ID of the form `mcp_<hex>`. Its `value` column
holds an access token and a refresh token. No repository file, log, issue, or
document records those token values.

This database is on a writable, 9p, host-to-L1 mount. Host
`~/.local/share/opencode` maps to `~/.host-config/local/share/opencode` in the
guest. Guest `~/.local/share/opencode` is a symlink to
`~/.host-config/local/share/opencode`. Because the directory is on the host,
the credential is host-readable. The database file mode is `0600`, so another
host user or container that mounts the directory needs file-owner or root
access. The host user and containers running as that owner or root can read
the tokens.

The storage decision is to **keep** the OpenCode data directory. The rejected
alternatives fail for these reasons:

- `XDG_DATA_HOME` moves the whole data directory, which also moves sessions and
  breaks the #287 mount contract.
- `OPENCODE_DB` changes only the database file name. The file stays in the same
  host-visible directory.
- OpenCode v2 has no per-credential path, and the v1 `mcp-auth.json` file is
  unused.
- A mode `0700` isolated location needs a different data directory, which has
  the same session and mount cost.

The policy accepts this exposure for the host user and any container or VM that
mounts `~/.local/share/opencode`. Run Miro authentication, sessions, and logout
only inside the L1 VM. Keep the host read-only as required by the #287 policy.

The Miro grant includes `boards:write`. The token can write to and delete board
items, and `canvas_update_from_svg` can delete widgets. Red Hat classifies Miro
as RH-Restricted (+PII).

Because the host directory is outside the VM lifecycle, the database
survives `devbox --stop` and `devbox --recreate`. An earlier inspection on
2026-12-03 on OpenCode v2.4.1 found 0 rows in table `credential` before sign-in.
Later on 2026-12-03, the operator signed in and ran
`scripts/verify-miro-credential-persistence.sh` on the host. Both stages passed.
After the run, table `credential` held one row, `opencode mcp list` showed
`miro connected`, and `user_who_am_i` succeeded. Full provisioning recreated
the VM (provisioning markers at 15:48).

Run `lima/miro-credential-status.sh` inside the VM to print row counts. Follow
`scripts/verify-miro-credential-persistence.sh` on the host to run the
persistence check. See
`docs/issue-558-miro-credential-persistence-walkthrough.md` for the procedure
and evidence record.

To delete the credential, follow these steps:

1. Run `opencode mcp logout miro` inside the VM to delete the row from the live
   database.
2. Open your Miro account settings and revoke the app.
3. Copies and backups of `opencode.db` keep the token. Delete those copies when
   full deletion is necessary.

`Board history` is the recovery path for an accidental deletion:

- **Activity:** Open the board sidebar. Open Board history. Open Activity.
  Click Restore on the deleted object. Board editors can use Activity, not
  visitors. Activity covers items deleted in the current session, items deleted
  within 30 minutes after a session ends, and otherwise the last 1000 deleted
  objects. Miro keeps Activity history for 90 days.
- **Versions:** Open the board menu. Select Board > History > Versions. Select a
  version, and restore it as a separate board. Only paid teams can use
  Versions, not free teams. Miro keeps Versions for 90 days.

For nested VMs, an L2 never receives the L1 data directory or its credentials.
Full-provisioning smokes use a task-local, credential-free source. Readiness
(`lima/probe-readiness.sh`) fails if any credential row appears in a non-L1 VM
(`miro-credential-status.sh --require-absent`). `--require-absent` exits with
status 2 when `opencode.db` exists but table `credential` is absent, because the
guard cannot prove absence.

## Session-data sharing policy (#287)

`~/.local/share/opencode` holds the session database, snapshots, and logs.
The host needs read visibility into it for session history and CodeBurn.
Issue #287 asked how the host and the L1 may share it. The decision: keep
the writable host-to-L1 mount at `~/.host-config/local/share/opencode`, and
add one rule for the host.

**Single-writer rule.** Only one OpenCode writer exists: the L1 `devbox
opencode` service. The host treats `~/.local/share/opencode` as read-only
at all times: session inspection, logs, and CodeBurn only. Do not run a
host-side OpenCode writer against the shared database. Run only the managed
`devbox opencode` service in the L1. Do not start a second OpenCode service
in the guest or on the host against the shared database. The host may
remove old log files manually; that is the only host-side write. The mount
stays writable because the L1 is the writer and the host reads. The mount
does not enforce the host's read-only side; the rule is a convention.

The evidence behind the rule:

- The 9p SQLite contention probe failed on 2026-10-02: the host held
  `BEGIN IMMEDIATE` while the L1's competing `BEGIN IMMEDIATE` succeeded.
  Concurrent host/L1 WAL writers are not validated on 9p.
- Virtiofs is not an option for this mount today. The #317 gid-mapping
  blocker, recorded by PR #512, keeps the template on 9p. The one
  physical-host virtiofs attempt failed with `EINVAL` on guest creates
  before the SQLite probe ran, so there is no virtiofs SQLite result.

The evidence does not establish that production session data stays intact
under concurrent writers. It does not establish that host reads during L1
writes are safe. It does not automate CodeBurn session parsing. No test
proves these.

The rule restrains the host, but the risk runs in both directions. The L1
holds the mount writable, so it can read, write, and delete the host
session data at all times, even when no host process runs. Back up the
host directory if the session history matters.

A host writer plus the running L1 service is an unsupported combination.
A violation can corrupt or lose session data. The user accepted this risk
for read-only host use.

Consequences: the L1 workflow keeps using `devbox opencode`; host session
history and CodeBurn stay available through the mount.

The readiness probe covers the mount's presence, the guest symlink shape,
and the guest-only parent ACL. It does not validate the host source path,
writability, or concurrency. The probe checks the guest link, not the host
source path. A symlinked host location is followed on 9p (see #486).

Revisit this policy when Lima supports gid mapping or passes the virtiofsd
translate flags, a physical-host virtiofs SQLite probe succeeds (#317), and
the host mount location resolves to a non-symlink path (#486).

## Virtiofs mount locations must not be symlinks

The Rust `virtiofsd` rejects a shared directory whose final path component
is a symlink. The failure happens before QEMU starts, and the error never
mentions symlinks:

```text
virtiofsd ... ERROR virtiofsd] Error entering sandbox: BindMountSharedDir(Os { code: 22, kind: InvalidInput, message: "Invalid argument" })
```

Observed 2026-11-10 inside the devbox L1 (limactl 2.2.1, virtiofsd 1.14.0 at
`/usr/libexec/virtiofsd`; issue #486): direct `virtiofsd --shared-dir` tests
showed that a symlink as the final component always fails, while the resolved
path, a directory inside it, and a local directory all pass. A symlink to a
local btrfs directory also fails. The trigger is the symlink, not the backing
filesystem.

This constraint is the root cause of the recorded "virtiofsd could not start
in this environment" startup failure. In the L1 guest, `~/src`, `~/kb`, and
the linked config paths are symlinks by design, so a nested VM created inside
the L1 with `mountType: virtiofs` and a `~/...` mount location fails at
virtiofsd startup. 9p is not affected, so the default template's `~/...`
locations work.

### Resolution pattern

Lima expands a `~/...` mount location against the host `HOME`, passes it to
virtiofsd unresolved, and re-resolves it against the current `HOME` on every
start. When creating a virtiofs VM, do one of these:

- Resolve every host mount location (`readlink -f`) before
  `limactl create`/`start`, and pass each resolved absolute path as the
  template's mount `location` (for example as a template parameter).
- Keep every host mount location a real directory.

The devbox template keeps `~/...` locations because its default mount type is
9p, which tolerates symlinks. A future virtiofs default (#317) must resolve
the locations first. The provisioned VM installs the Rust `virtiofsd` package
so nested virtiofs evaluation is possible; the QEMU-packaged `qemu-virtiofsd`
is not sufficient.

The recursive-tier check `test_virtiofs_shared_dir_requires_a_resolved_location`
in `tests/vm/test_recursive_vm.py` makes this repeatable: it starts a nested
virtiofs VM whose mount location is a symlink and asserts the failure, then
starts the same VM shape with the resolved directory and asserts the virtiofs
mount plus guest create/write and host-side visibility.

## Guest gid must match the host gid (#317)

On the physical host, the failure of guest create/write operations under
virtiofs is attributed to a virtiofsd gid-mapping limit. Virtiofs mounts and
host-to-guest reads succeed, but guest create/write operations fail with
`EINVAL` (`Invalid argument`). The physical boundary was not re-run in this
validation, but virtiofs mounts started reliably in the nested runs, and the
recorded physical-host attempt served reads before its creates failed. The
failure has a three-part cause:

1. Lima v2.2.1 `VirtiofsdCmdline` (`pkg/driver/qemu/qemu.go`) passes only
   `--socket-path` and `--shared-dir` to virtiofsd.
2. virtiofsd 1.14.0 (`/usr/libexec/virtiofsd`, RPM
   `virtiofsd-1.14.0-1.fc44.x86_64`) uses its default `--sandbox=namespace`.
   That user namespace maps exactly one uid and one gid: the identity of the
   user that started `limactl`.
3. Lima sets the guest user's uid from the host, but `limatype.User` has no gid
   field. The guest keeps the image default gid, and Lima cannot set the guest
   primary gid from a template.

Upstream issue lima-vm/lima#2152 records this failure and remains open.

The #317 triage update on 2026-11-12 recorded physical-host values: host user
uid 101587 and primary gid 101587, but L1 guest user uid 101587 and primary gid
1000. Testing inside the L1 on 2026-11-17 with limactl 2.2.1, QEMU 10.2.2, and
virtiofsd 1.14.0 reproduced this behavior. In this nested check, "host" means
the L1. A nested L2 virtiofsd process reported that `/proc/<pid>/uid_map`
contained `101587 101587 1` and `/proc/<pid>/gid_map` contained `1000 1000 1`:

```text
101587 101587 1
1000 1000 1
```

When the primary gid of the L2 guest user was 4242, guest creates in the
virtiofs mount failed with `Invalid argument` and created no host file. When the
guest primary gid matched the L1 host's gid (1000), guest creates succeeded,
and the host observed the file with gid 1000.

The new recursive-tier test `test_virtiofs_guest_gid_must_match_host_gid` in
`tests/vm/test_recursive_vm.py` records `/proc/<pid>/uid_map` and `gid_map`. It
reproduces the `EINVAL` failure and proves the guest-gid alignment workaround.
The test passed in the L1 on 2026-11-17 (`1 passed`, 35.69 s).

Two workarounds were tested on 2026-11-17 in a nested L2:

- **Guest gid alignment at provision time:** A system provision script can
  create a group with the host gid and run `usermod -g` with that group. In
  tests, a user-mode provision script was measured to run with the new gid in
  the same boot. An aligned primary gid then uses the mapped gid, and the nested
  check proves that an aligned gid makes a guest create succeed. However, Lima
  SSH session machinery resolves credentials before boot scripts run.
  Interactive `limactl shell` sessions keep the gid that the persistent SSH
  session resolved at boot, and a VM restart refreshes it. Refreshing a primary
  gid by terminating the guest user session was not tested. Because Lima cannot
  set the primary gid from the template, this approach requires plumbing in the
  host gid and restarting the VM after first boot.
- **Virtiofsd translate flags:** `--translate-uid` and `--translate-gid` work
  while `--sandbox=namespace` remains active. Lima v2.2.1 reads only `type` and
  `binary` from the vhost-user JSON description in
  `~/.local/share/qemu/vhost-user/*.json` (which Lima searches before
  `/usr/share/qemu/vhost-user`). The tested override pointed `binary` at a
  wrapper script that execs `/usr/libexec/virtiofsd` with
  `--translate-uid squash-guest:0:<host uid>:4294967295` and
  `--translate-gid squash-guest:0:<host gid>:4294967295`. A guest create with
  gid 4242 succeeded without virtiofsd warnings, and both sides saw
  `<host uid>:<host gid>`. Lima does not pass these flags, and the override
  affects every Lima VM that the host user starts. The repository does not
  adopt this override.

The decision is to keep 9p. No supported template or launcher change fixes the
physical-host failure. Revisit virtiofs when Lima supports gid mapping or passes
the translate flags. A direct host-to-L1 performance comparison is not relevant
to the decision until guest create/write operations succeed on that boundary.
Validating that boundary still requires a run on a supported physical host.

Direct host-to-L1 9p baseline measurements recorded on 2026-11-17 show that the
direct 9p baseline is adequate for the measured workloads. For the 1,500-file
workload, direct 9p achieved a median of 5.668 s compared to 4.834 s for nested
virtiofs. For the 200-transaction loop, direct 9p achieved a median of 0.248 s
compared to 0.229 s for nested virtiofs. The large gap in the 2026-09-29
benchmark came from stacking 9p on 9p in a nested L2 VM. A direct virtiofs
comparison stays blocked until guest writes succeed. See
[`directory-sharing-benchmark.md`](directory-sharing-benchmark.md) for details
and comparison data.

## Validation notes

- Template tests compare the configured mount set with provisioning links and
  readiness checks; the inline Lima readiness probe is kept byte-for-byte in
  sync with `probe-readiness.sh`.
- The provisioned-VM check verifies that `coderabbit` matches its manifest pin
  and that the writable host config is mounted only at the L1's protected
  `.host-config/coderabbit` target. The recursive L2 test confirms that target
  is not mounted in a nested VM.
- The provisioned-VM test reads a KB sentinel through the canonical guest
  `~/kb` path, in addition to checking the live mount and absolute worktree
  alias. A missing or unreadable KB mount is a readiness failure.
- The fresh-VM CI `vm` tier checks that a sentinel in the host's disposable
  OpenCode data directory is readable in L1 and that an L1 write is visible
  back on the host. Before the VM test suite, it runs bounded host/L1 SQLite
  contention against a uniquely named, test-only WAL database in that
  disposable directory. On a passing contention check, the runner stops L1,
  snapshots the database and optional WAL into a private host-only directory,
  and checks exact rows plus `PRAGMA integrity_check` from both sides. The probe
  never touches production session data.
- The 2026-10-02 outer-host run with default 9p failed because the host held
  `BEGIN IMMEDIATE` while L1's competing `BEGIN IMMEDIATE` succeeded. The helper
  rolled back that unexpected L1 transaction before any additional writes. No
  production data was used, and the exact lock-versus-WAL/SHM mechanism remains
  unknown. Concurrent host/L1 WAL writers must not be treated as safe or
  validated on this 9p stack; the assertion remains enabled. GitHub's VM tier
  was skipped because `/dev/kvm` was unavailable, and CI has no physical-host
  integration job for this boundary.
- To opt in to the #287 disposable virtiofs SQLite probe, run the command from
  the physical/outer Linux host with Lima/QEMU. It runs #287's SQLite probe
  before the VM tests; it is not #268's full mixed-write benchmark. Running it
  inside the devbox L1 starts a nested L2 and tests a nested boundary instead
  of the physical-host-to-L1 filesystem boundary:

  ```shell
  DEVBOX_VM_TEST_MOUNT_TYPE=virtiofs scripts/run-vm-ci.sh vm
  ```

  An optional sanitized-wrapper form also preserves the non-secret control:

  ```shell
  DEVBOX_VM_TEST_MOUNT_TYPE=virtiofs \
    scripts/sanitized-test.sh -- scripts/run-vm-ci.sh vm
  ```

  The override applies only to the `vm` tier. `run-vm-ci.sh` validates it and
  unsets it before child/guest commands. Linux/QEMU virtiofs requires the Rust
  `virtiofsd`; QEMU-packaged `qemu-virtiofsd` is not sufficient. Startup failure
  is fatal and never falls back to 9p. The override is passed only to the first
  Lima start that creates the temporary instance, and that create-time mount
  choice persists through the SQLite probe's stop/restart. When unset, the
  template's 9p default is used without a runtime mount-type assertion (the
  template test pins 9p); a set-empty value is rejected. Only exact `9p` and
  `virtiofs` values are accepted, and the `recursive` tier rejects any set
  override. For explicit overrides, runner output logs the requested type at
  creation, then records requested and effective `findmnt` FSTYPE for L1's
  `~/.local/share/opencode` after first start and stop/restart; any mismatch
  fails the run. This does not change the template, normal `devbox` launcher,
  or CI workflow default. Issue #287 is decided by the "Session-data sharing
  policy (#287)" section above: the shared mount stays RW, the L1 service
  stays the only writer, and the host stays read-only at all times.
- The recursive tests mount only explicitly staged test inputs: a read-only
  staged checkout snapshot for the repository checks and a read-only OpenCode
  executable for the concurrent-service soak. The marker provisioner is staged
  locally and embedded with Lima's `provision.file`; it is not mounted. The
  concurrent test starts two L2 VMs, starts a managed OpenCode service in each,
  checks distinct and stable registrations over a 15-second soak, and verifies
  their state files are on each L2's local block filesystem rather than a
  shared host/L1 mount.
- The shared session-data mount is retained for host visibility and CodeBurn.
  Guest-to-guest SQLite and session visibility have prior coverage (#269).
  John's manual CodeBurn observation was that a completed L1 session appeared
  on the physical host. This confirms basic completed-session visibility only;
  it was not concurrent-read testing.
  When the VM tier runs, CI exercises only disposable cross-boundary SQLite
  concurrency: it does not establish production database integrity, automate
  CodeBurn session parsing, or validate other mount types. Do not generalize
  this probe to production session data or other filesystems/mount
  configurations.
