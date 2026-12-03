# Issue 557: Always-on Miro MCP in the OpenCode overlay

<!-- showboat-id: 8c226606-ccd0-4be0-be35-f0068706550a -->

## Why and what changed

Issue 557 adds the Miro MCP server to the generated OpenCode overlay. The
server is always on. The overlay has no `DEVBOX_MIRO_MCP` gate.

Every session gets these Miro settings:

- Type: `remote`.
- URL: `https://mcp.miro.com/`.
- OAuth: enabled with the server default scopes.
- `disabled`: `false`.

The entry has no `headers` key and no `oauth.scope` key. The default scopes
are `boards:read boards:write openid email`. The overlay contains no Miro
credential. Each user must run `opencode mcp auth miro` one time in the VM.
Sign-in needs a browser.

If you added a `miro` entry to `~/.config/opencode/opencode.json` or
`opencode.jsonc` during the issue 556 trial, remove it and restart the
managed service. The overlay now supplies the entry.

The team accepted these risks:

- Red Hat classifies Miro as RH-Restricted (+PII).
- The granted token can write to and delete board items.
- After authentication, every session loads the Miro tool definitions.

## See it work

This command prints the `miro` entry from the generated overlay. It uses a
sanitized environment, so no credential variable can add servers to the
overlay.

```bash
env -i PATH="$PATH" python3 lima/opencode_config.py | jq '.mcp.servers.miro'
```

```output
{
  "type": "remote",
  "url": "https://mcp.miro.com/",
  "oauth": {},
  "disabled": false
}
```

## Overlay assertions

This script asserts the exact mapping. It also checks that the entry has no
`headers` key, that `oauth` has no `scope` key, and that `disabled` is false.

```python3
import json
import os
import subprocess
import sys

env = {"PATH": os.environ["PATH"]}
overlay = json.loads(
    subprocess.check_output([sys.executable, "lima/opencode_config.py"], env=env)
)
miro = overlay["mcp"]["servers"]["miro"]
expected = {
    "type": "remote",
    "url": "https://mcp.miro.com/",
    "oauth": {},
    "disabled": False,
}
assert miro == expected
assert "headers" not in miro
assert "scope" not in miro["oauth"]
assert miro["disabled"] is False
print("PASS: miro matches the expected mapping")
print("PASS: no headers key, no oauth.scope key, disabled is false")
```

```output
PASS: miro matches the expected mapping
PASS: no headers key, no oauth.scope key, disabled is false
```

## Real OpenCode parser acceptance

This probe runs the installed OpenCode `debug config` command against the
generated overlay. It uses a scratch `HOME` under `/tmp/opencode/`. It
disables all MCP servers, so no MCP server process starts. The probe stops
the scratch service and deletes the scratch `HOME`.

```bash
set -euo pipefail
root=$(mktemp -d /tmp/opencode/issue557-schema.XXXXXX)
export HOME="$root/home"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_STATE_HOME="$HOME/.local/state"
mkdir -p "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME"
cleanup() {
  opencode service stop >/dev/null 2>&1 || true
  rm -rf "$root"
}
trap cleanup EXIT

export OPENCODE_CONFIG_CONTENT="$(
  env -i PATH="$PATH" python3 lima/opencode_config.py |
    jq -c '.mcp.servers |= with_entries(.value.disabled = true)'
)"
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')
opencode service set port "$port" >/dev/null

echo "opencode: $(opencode --version)"
opencode debug config >"$root/config.json"
echo "debug config exit: 0"
python3 - "$root/config.json" <<'PY'
import json
import sys

sources = json.load(open(sys.argv[1]))
entries = [
    source["info"]["mcp"]["servers"]["miro"]
    for source in sources
    if source.get("info", {}).get("mcp", {}).get("servers", {}).get("miro")
]
assert entries, "OpenCode did not accept the miro overlay entry"
print("miro entry:", json.dumps(entries[0], sort_keys=True))
PY
```

```output
opencode: opencode v2.3.2
debug config exit: 0
miro entry: {"disabled": true, "oauth": {}, "type": "remote", "url": "https://mcp.miro.com/"}
```

The probe sets `disabled` to true for every server. This prevents an MCP
server process start. The other fields are the same as in the overlay. A true
`disabled` value does not test the Miro connection.

## Automated tests

These non-VM unit tests pass. The output shows the result line only.

```bash
set -o pipefail
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/my-sandbox-557-miro-mcp-always-on"
uv run --extra test pytest tests/unit/test_lima_opencode_config.py \
  -m "not vm" -q | tail -n 1 | sed -E 's/ in [0-9.]+s$//'
```

```output
33 passed, 1 deselected
```

```bash
set -o pipefail
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/my-sandbox-557-miro-mcp-always-on"
uv run --extra test pytest tests/unit/test_lima_provider_env.py -q |
  tail -n 1 | sed -E 's/ in [0-9.]+s$//'
```

```output
20 passed
```

## Limitations

- This L1 VM has OpenCode `v2.3.2`. The guest manifest says `2.4.0`, and the
  repository pins `2.4.1`. The repository `vm` schema test asserts the guest
  version and fails here for that pre-existing reason. The parser probe above
  uses `v2.3.2`.
- The CI VM tier skipped on this PR because the runner has no `/dev/kvm`. A
  separate probe with the pinned OpenCode `2.4.1`, installed from npm under
  `/tmp/opencode/opencode-2.4.1`, returned exit `0` and the same `miro` entry.
  To repeat it, run the same parser probe with that installation's
  `node_modules/.bin` directory first on `PATH`.
- This demo does not complete Miro sign-in. Sign-in needs interactive user
  consent in a browser. The
  [issue 556 walkthrough](issue-556-miro-mcp-oauth-walkthrough.md) already
  proved OAuth sign-in, credential reuse, and board write and delete.

## Reproduce and clean up

Run these commands from this worktree. They repeat the overlay check, the
non-VM unit tests, and the scratch cleanup:

```bash
env -i PATH="$PATH" python3 lima/opencode_config.py |
  jq '.mcp.servers.miro'
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/my-sandbox-557-miro-mcp-always-on"
uv run --extra test pytest tests/unit/test_lima_opencode_config.py \
  -m "not vm" -q
uv run --extra test pytest tests/unit/test_lima_provider_env.py -q
rm -rf /tmp/opencode/issue557-schema.*
```

The parser probe in "Real OpenCode parser acceptance" removes its own scratch
`HOME`. The `rm -rf` command above removes a directory left by an interrupted
probe.

To sign in one time, run `opencode mcp auth miro` in the VM. To remove the
stored credential, run `opencode mcp logout miro` in the VM. That command
removes only the stored credential. The overlay keeps the server enabled. After
the next sign-in, the tool definitions load in every session again.
