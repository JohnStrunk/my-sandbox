# Issue 558: Miro MCP OAuth credential persistence and exposure bounds

## Why and what changed

Issue 558 records where the Miro OAuth token lives and what exposure the
host-backed mount creates. It also records the removal and recovery procedures,
and adds a check that keeps L2 VMs credential-free.

Changed and added files:

- `README.md`
- `docs/issue-558-miro-credential-persistence-walkthrough.md`
- `lima/README.md`
- `lima/devbox.yaml`
- `lima/miro-credential-status.sh`
- `lima/mount-policy.md`
- `lima/probe-readiness.sh`
- `scripts/verify-miro-credential-persistence.sh`
- `tests/unit/test_lima_template.py`
- `tests/unit/test_miro_credential_status.py`

## Where the credential lives

OpenCode v2 stores the Miro OAuth tokens in table `credential` inside
`~/.local/share/opencode/opencode.db`. In this L1 guest,
`~/.local/share/opencode` is a symlink to the writable 9p mount at
`~/.host-config/local/share/opencode`.

These commands inspect the mount, the symlink, the database file permissions,
and the current row count:

```bash
findmnt -rn -T "$HOME/.local/share/opencode" -o FSTYPE,SOURCE,TARGET
readlink "$HOME/.local/share/opencode"
stat -c '%n mode=%a owner=%U:%G' "$HOME/.local/share/opencode/opencode.db"
bash lima/miro-credential-status.sh; echo "exit: $?"
bash lima/miro-credential-status.sh --require-absent; echo "exit: $?"
```

```output
9p lima-734cab068b119b0d /home/jstrunk.guest/.host-config/local/share/opencode
/home/jstrunk.guest/.host-config/local/share/opencode
/home/jstrunk.guest/.local/share/opencode/opencode.db mode=600 owner=jstrunk:UNKNOWN
miro-credential-status: database=present rows=0
exit: 3
miro-credential-status: database=present rows=0
exit: 0
```

The row count is `0` because no Miro sign-in occurred in this L1.

## Database-level persistence evidence

This read-only query compares the `session_v2` row timestamps in `opencode.db`
with the current VM boot time. It prints only row counts and timestamps.

```bash
uptime -s
python3 - "$HOME/.local/share/opencode/opencode.db" "$(date -d "$(uptime -s)" +%s)" <<'PY'
import datetime
import sqlite3
import sys

db_path = sys.argv[1]
boot_ms = int(sys.argv[2]) * 1000
conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
try:
    total, before, earliest_ms, latest_ms = conn.execute(
        """
        SELECT
            count(*),
            count(CASE WHEN time_created < ? THEN 1 END),
            min(time_created),
            max(time_created)
        FROM session_v2
        """,
        (boot_ms,),
    ).fetchone()
finally:
    conn.close()

def fmt(ms):
    return datetime.datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%dT%H:%M:%S")

print(f"total_sessions={total}")
print(f"created_before_boot={before}")
print(f"earliest={fmt(earliest_ms)}")
print(f"latest={fmt(latest_ms)}")
PY
```

```output
2026-12-03 13:16:20
total_sessions=5569
created_before_boot=5552
earliest=2026-09-29T09:17:34
latest=2026-12-03T13:38:14
```

The evidence shows that the database file persisted across earlier VM restarts,
and it does not test a token. See
[Verified persistence result (2026-12-03)](#verified-persistence-result-2026-12-03)
for the verified token-level result.

## See the guard work (demo)

This demo creates a private temporary database with the `credential` schema
from `opencode.db` and inserts one fake row. It tests
`miro-credential-status.sh` with one row and with zero rows, then deletes the
temporary directory.

```bash
set -euo pipefail
root="$(mktemp -d /tmp/opencode/issue558-demo.XXXXXX)"
chmod 0700 "$root"
cleanup() {
  rm -rf "$root"
}
trap cleanup EXIT

db="$root/opencode.db"
python3 - "$db" <<'PY'
import sqlite3
import sys

fake_token = "fake-miro-oauth-token-demo"  # pragma: allowlist secret
conn = sqlite3.connect(sys.argv[1])
conn.execute(
    """
    CREATE TABLE credential (
        id text PRIMARY KEY,
        integration_id text,
        label text NOT NULL,
        value text NOT NULL,
        connector_id text,
        method_id text,
        active integer,
        time_created integer NOT NULL,
        time_updated integer NOT NULL
    )
    """
)
conn.execute(
    """
    INSERT INTO credential (
        id, integration_id, label, value, active, time_created, time_updated
    ) VALUES (?, ?, ?, ?, ?, ?, ?)
    """,
    ("cred_demo", "mcp_demo0000", "miro", fake_token, 1, 1764760000000, 1764760000000),
)
conn.commit()
conn.close()
PY

set +e
bash lima/miro-credential-status.sh --database "$db"
echo "default mode exit: $?"
bash lima/miro-credential-status.sh --database "$db" --require-absent
echo "require-absent mode exit: $?"

python3 - "$db" <<'PY'
import sqlite3
import sys

conn = sqlite3.connect(sys.argv[1])
conn.execute("DELETE FROM credential")
conn.commit()
conn.close()
PY

bash lima/miro-credential-status.sh --database "$db" --require-absent
echo "empty table require-absent exit: $?"
```

```output
miro-credential-status: database=present rows=1
default mode exit: 0
miro-credential-status: database=present rows=1
require-absent mode exit: 1
miro-credential-status: database=present rows=0
empty table require-absent exit: 0
```

In default mode, one row prints `rows=1` and exits `0`. With
`--require-absent`, one row prints `rows=1` and exits `1`, which is the L2
readiness guard behavior. An empty table prints `rows=0` and passes
`--require-absent` with exit `0`. The guard never reads the `value` column.

When `opencode.db` exists without table `credential`, default mode reports
`rows=0` with exit `3`. In `--require-absent` mode, the guard fails closed with
exit `2`:

```bash
set -euo pipefail
root="$(mktemp -d /tmp/opencode/issue558-demo-missing.XXXXXX)"
chmod 0700 "$root"
cleanup() {
  rm -rf "$root"
}
trap cleanup EXIT

db="$root/opencode.db"
python3 - "$db" <<'PY'
import sqlite3
import sys

conn = sqlite3.connect(sys.argv[1])
conn.execute("CREATE TABLE other_table (id INTEGER)")
conn.commit()
conn.close()
PY

set +e
bash lima/miro-credential-status.sh --database "$db"
echo "default mode exit: $?"
bash lima/miro-credential-status.sh --database "$db" --require-absent
echo "require-absent mode exit: $?"
```

```output
miro-credential-status: database=present rows=0
default mode exit: 3
miro-credential-status: database exists but table 'credential'  is absent; absence cannot be proved
require-absent mode exit: 2
```

In this case, `--require-absent` writes nothing to stdout, prints the error to
stderr, and exits `2` because the guard cannot prove absence.

## Host procedure and verified result

Inside a managed guest, `scripts/verify-miro-credential-persistence.sh` refuses
to run because `devbox --stop` ends active guest sessions:

```bash
bash scripts/verify-miro-credential-persistence.sh; echo "exit: $?"
```

```output
verify-miro-credential-persistence: this script is host-side and must run on the host, not inside the guest.
verify-miro-credential-persistence: note that 'devbox --stop' ends an active guest session.
exit: 1
```

To run the persistence check, follow these steps from a host terminal:

1. Check whether `opencode.db` holds a Miro credential row. If
   `bash lima/miro-credential-status.sh` reports `rows=0`, open a guest shell
   with `devbox`, run `opencode mcp auth miro`, and complete sign-in in the host
   browser.
2. Save active guest work because `devbox --stop` ends active guest sessions.
3. Change to the repository root on the host and run
   `bash scripts/verify-miro-credential-persistence.sh`.
4. Wait for stage 1 (precheck), stage 2 (`devbox --stop` and restart probe),
   and stage 3 (`devbox --recreate` and fresh-VM probe) to pass.
5. Start `devbox opencode` in the fresh VM and call `user_who_am_i` in a
   session to check that the token still authorizes.

The persistence script runs only on the host because Miro sign-in requires a
host browser, and `devbox --stop` and `devbox --recreate` end an active guest
session.

### Verified persistence result (2026-12-03)

On 2026-12-03, the operator ran
`bash scripts/verify-miro-credential-persistence.sh` on the host, and both
stages passed: the credential row survived `devbox --stop` and
`devbox --recreate`.

```text
miro-credential-status: database=present rows=1
status exit=0
miro-credential-status: database=present rows=1
require-absent exit=1
✓ miro        connected
boot=2026-12-03 15:48:37
L1
```

In an OpenCode session, `user_who_am_i` succeeded and returned a user, team,
workspace, and org identity, and this record omits the ID values.

Guest boot occurred at `2026-12-03 15:48:37`, `/var/lib/devbox-vm` has birth
time `2026-12-03 15:48:52`, and `/etc/devbox/tool-versions.json` has birth time
`2026-12-03 15:48:53`. Only full provisioning creates these files, so the VM was
recreated, not only restarted.

Neither `scripts/verify-miro-credential-persistence.sh` nor this record contains
token values.

## Tests and lint

All unit tests, shell syntax checks, ShellCheck checks, and Markdown lint
checks pass:

```bash
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/my-sandbox-558"
uv run --extra test pytest -q tests/unit/test_miro_credential_status.py tests/unit/test_lima_template.py -k "miro or credential or probe_checks_exactly or provision_and_probe or mount_policy"
bash -n lima/miro-credential-status.sh scripts/verify-miro-credential-persistence.sh; echo "bash -n exit: $?"
shellcheck --external-sources lima/miro-credential-status.sh scripts/verify-miro-credential-persistence.sh; echo "shellcheck exit: $?"
markdownlint-cli2 --config .github/markdownlint-cli2.yaml docs/issue-558-miro-credential-persistence-walkthrough.md
```

```output
...................                                                      [100%]
19 passed, 77 deselected in 1.26s
bash -n exit: 0
shellcheck exit: 0
markdownlint-cli2 v0.24.2 (markdownlint v0.42.2)
Finding: docs/issue-558-miro-credential-persistence-walkthrough.md !.agents/** !.claude/** !.github/pull_request_template.md !**/node_modules/**
Linting: 1 file
Summary: 0 issues in 0 files
```

This walkthrough records no Miro credential values.

## Acceptance criteria status

| Issue 558 criterion | Status | Reference or missing action |
| --- | --- | --- |
| A recorded result that a token survives `devbox --stop` and a new session. | Satisfied | Section "Verified persistence result (2026-12-03)" above and `lima/mount-policy.md`. |
| A recorded result that a token survives `devbox --recreate`. | Satisfied | Section "Verified persistence result (2026-12-03)" above and `lima/mount-policy.md`. |
| `lima/mount-policy.md` names the credential location, the backing mount, the host-visibility exposure, and the write capability of the token. | Satisfied | Section "Miro MCP OAuth credential (#558)" in `lima/mount-policy.md` and "Where the credential lives" above. |
| Miro board history is documented as the recovery path for an accidental deletion, with the steps. | Satisfied | Section "Miro MCP OAuth credential (#558)" in `lima/mount-policy.md` and "Miro board history" in `lima/README.md`. |
| A documented logout and revocation procedure. | Satisfied | Section "Miro MCP OAuth credential (#558)" in `lima/mount-policy.md` and "Miro MCP with OAuth" in `lima/README.md`. |
| The L2 credential-free boundary stays enforced, with a check. | Satisfied | `lima/miro-credential-status.sh --require-absent` in `lima/probe-readiness.sh` and `lima/devbox.yaml`. It fails closed when table `credential` is absent, as shown in "See the guard work (demo)". |
| No credential material in the repository, in logs, or in issue comments. | Satisfied | Guarded in `lima/miro-credential-status.sh`, `scripts/verify-miro-credential-persistence.sh`, and "Tests and lint". |

## Reviewer notes

The persistence result comes from one operator-run session, and the repository
records counts and status only. This work does not change the
`~/.local/share/opencode` mount, and it does not add a per-credential storage
location.
