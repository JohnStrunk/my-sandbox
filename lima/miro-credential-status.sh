#!/bin/bash
# Report whether the OpenCode database holds OAuth credential rows.
# The script never reads or prints credential material. It counts rows only.
# The host verification script and the readiness probe use this script.
set -euo pipefail

usage() {
  echo "usage: miro-credential-status.sh [--database PATH] [--require-absent]" >&2
  exit 2
}

database="$HOME/.local/share/opencode/opencode.db"
require_absent=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --database)
      [[ $# -ge 2 ]] || usage
      database="$2"
      shift 2
      ;;
    --require-absent)
      require_absent=1
      shift
      ;;
    *)
      usage
      ;;
  esac
done

status="present"
rows=0

if [[ ! -e "$database" ]]; then
  # A missing file is a valid state: no credential can leak.
  status="absent"
else
  if [[ ! -f "$database" ]]; then
    echo "miro-credential-status: database exists but is not a regular file" >&2
    exit 2
  fi
  # Count rows only. Never select the value column or any other column.
  # The value column holds access and refresh tokens. This script must
  # not expose credential material, not even to a failing log or shell.
  if ! rows="$(
    /usr/bin/python3 -I -S - "$database" <<'PY'
import sqlite3
import sys

path = sys.argv[1]
try:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        found = connection.execute(
            "SELECT count(*) FROM sqlite_master "
            "WHERE type = 'table' AND name = 'credential'"
        ).fetchone()
        if found[0] == 0:
            # A database without the credential table holds no rows, but
            # absence cannot be proved, so report a distinct token.
            print("missing-table")
        else:
            print(connection.execute("SELECT count(*) FROM credential").fetchone()[0])
    finally:
        connection.close()
except Exception:
    # Fail closed. Do not print exception details; they can hold file data.
    raise SystemExit(2)
PY
  )"; then
    echo "miro-credential-status: cannot read or query the database" >&2
    exit 2
  fi
  if [[ "$rows" == "missing-table" ]]; then
    if [[ "$require_absent" == 1 ]]; then
      echo "miro-credential-status: database exists but table 'credential' "\
        "is absent; absence cannot be proved" >&2
      exit 2
    fi
    rows=0
  fi
fi

printf 'miro-credential-status: database=%s rows=%s\n' "$status" "$rows"

if [[ "$require_absent" == 1 ]]; then
  if [[ "$rows" != 0 ]]; then
    exit 1
  fi
  exit 0
fi

if [[ "$rows" == 0 ]]; then
  exit 3
fi
exit 0
