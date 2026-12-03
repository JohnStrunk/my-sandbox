#!/bin/bash
# Verify issue 558: the Miro MCP OAuth credential survives a VM stop and a
# VM recreation. The script runs on the host, from a host terminal. It never
# runs inside the guest, and it never reads or prints credential material.
#
# Warning: `devbox --stop` ends an active guest session. Save guest work
# before you run this script.
#
# Procedure:
#   1. Precheck: the shared OpenCode database must hold at least one
#      credential row. If it does not, sign in first with
#      `opencode mcp auth miro` (see lima/README.md#miro-mcp-with-oauth).
#   2. Stop the VM with `devbox --stop`. The next probe starts the VM.
#   3. Recreate the VM with `devbox --recreate`. This deletes and rebuilds
#      the VM. The probe runs as the recreate command. It starts after the
#      fresh VM is ready. No guest shell opens.
#
# The guest probe prints the row count and the `miro` line of
# `opencode mcp list` only. It never selects the `value` column.
#
# Manual step after this script passes: in an OpenCode session, call
# `user_who_am_i` to confirm the token still authorizes.
set -euo pipefail

fail() {
  echo "verify-miro-credential-persistence: $*" >&2
  exit 1
}

repo_root="$(cd -- "$(dirname -- "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"

# The marker exists only inside a managed guest. This script is host-side.
if [[ -e /etc/devbox/vm-level ]]; then
  echo "verify-miro-credential-persistence: this script is host-side and must run on the host, not inside the guest." >&2
  echo "verify-miro-credential-persistence: note that 'devbox --stop' ends an active guest session." >&2
  exit 1
fi

command -v limactl >/dev/null 2>&1 || fail "limactl is not on PATH"
[[ -x "$repo_root/devbox" ]] \
  || fail "the repo launcher '$repo_root/devbox' is missing or not executable"

# The guest sees the same absolute repo path because ~/src is mounted
# same-path, so use that path inside the VM. Run from the repo root so the
# launcher can map the working directory into the guest.
cd "$repo_root"

# The status script exits nonzero when rows are absent, so tolerate its
# exit code. The probe must always reach `opencode mcp list`. Never select
# the `value` column or the database path.
probe="\"$repo_root/lima/miro-credential-status.sh\" || true; opencode mcp list 2>/dev/null | grep -i miro || true"

# Extract the row count from the status line in captured probe output.
# Provisioning log lines do not match and stay out of the parse. When no
# status line is present, print nothing and fail.
_parse_rows() {
  local rows
  rows="$(sed -n 's/^miro-credential-status: database=[a-z]* rows=\([0-9][0-9]*\)$/\1/p' <<<"$1" | tail -n1)"
  [[ -n "$rows" ]] || fail "could not parse the row count from the guest probe output"
  printf '%s\n' "$rows"
}

# Run the guest probe and set PROBE_ROWS to the parsed row count.
# The probe prints the safe status line and at most the `miro` line.
PROBE_ROWS=""
run_probe() {
  local output
  output="$("$repo_root/devbox" "$@")" \
    || fail "the guest probe failed (devbox $1)"
  printf '%s\n' "$output"
  PROBE_ROWS="$(_parse_rows "$output")"
}

# Recreate the VM and run the probe as the recreate command. `devbox
# --recreate` runs its command after the fresh VM is ready, so no guest
# shell opens. Stderr (provisioning progress) streams live. Stdout carries
# the probe output and is captured, printed, and parsed.
run_recreate_probe() {
  run_probe --recreate bash -lc "$probe"
}

printf '==> Stage 1/3: precheck - the shared OpenCode database holds a credential row\n'
run_probe bash -lc "$probe"
if [[ "$PROBE_ROWS" == 0 ]]; then
  echo "verify-miro-credential-persistence: sign in first with: opencode mcp auth miro" >&2
  echo "verify-miro-credential-persistence: see lima/README.md#miro-mcp-with-oauth" >&2
  exit 1
fi

printf '==> Stage 2/3: devbox --stop, then start again\n'
"$repo_root/devbox" --stop
run_probe bash -lc "$probe"
[[ "$PROBE_ROWS" != 0 ]] \
  || fail "stage 2 (devbox --stop): the OpenCode database holds no credential rows"
printf 'PASS: an OpenCode credential row survives devbox --stop\n'

printf '==> Stage 3/3: devbox --recreate, then run the probe in the fresh VM\n'
printf 'devbox --recreate deletes and rebuilds the VM.\n'
run_recreate_probe
[[ "$PROBE_ROWS" != 0 ]] \
  || fail "stage 3 (devbox --recreate): the OpenCode database holds no credential rows"
printf 'PASS: an OpenCode credential row survives devbox --recreate\n'

printf 'PASS: an OpenCode credential row survives devbox --stop and devbox --recreate\n'
printf 'Manual step: in an OpenCode session, call user_who_am_i to confirm the Miro token still authorizes.\n'
