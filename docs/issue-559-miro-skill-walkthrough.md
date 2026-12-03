# Issue 559: Staged Miro MCP guidance skill

<!-- Captured with Showboat 0.6.1 on 2026-12-03 -->
<!-- showboat-id: 5bd4f9ad-4878-4b26-b701-64dac91763e9 -->

## Why and what changed

The devbox OpenCode overlay enables the remote Miro MCP server (`miro` at
`https://mcp.miro.com/`) by default. After a user signs in with OAuth, the
granted token includes `boards:write` access. Without clear rules, an agent
can guess board IDs or fetch large boards. It can also run destructive SVG
updates, switch teams without consent, or mishandle RH-Restricted (+PII) data.

Issue 559 adds a small local skill at `lima/agent-skills/miro/SKILL.md`. It is
not a vendored `miroapp/miro-ai` tree. `lima/provision-user.sh` stages both
`devbox-tools` and `miro` into `$HOME/.agents/skills/` inside the guest.

Scope: this change adds guidance, staging, readiness checks, README updates,
and tests only. It does not change the runtime or the OpenCode MCP config.

Key changes in commit `2cd99c2`:

- `lima/agent-skills/miro/SKILL.md`: sets rules for `user_who_am_i` first,
  full board URLs or `?moveToWidget=` scoping, and frame scoping on large
  boards. It also covers write safety, destructive `canvas_update_from_svg`
  (`data-miro-id`, deletes absent items), board-history recovery, and one team
  per connection. It also states daily caps (2,000 Business, 10,000
  Enterprise), 2026 tool removals, and VM-only OAuth login and logout. Finally,
  it covers local logout versus Miro-side grant revocation, RH-Restricted
  (+PII) handling, and the web-UI fallback.
- `lima/provision-user.sh`: loops over `devbox-tools` and `miro`, fails fast
  if a source directory is missing, and copies updates into
  `$HOME/.agents/skills/`.
- `lima/probe-readiness.sh` and `lima/devbox.yaml`: require a readable
  `$HOME/.agents/skills/miro/SKILL.md` for readiness.
- `lima/agent-skills/devbox-tools/SKILL.md`: points Miro sessions to the
  staged `miro` skill.
- `tests/unit/test_miro_skill.py`, `tests/unit/test_lima_template.py`,
  `tests/vm/test_provisioned_vm.py`, `README.md`, and `lima/README.md`: add
  unit checks, update VM checks, and document the staged skill.

## See it work

The commands below run locally in the worktree. They show the validated commit
(not current `HEAD`), staged skill rules, staging loop, readiness checks, unit
tests, and valid YAML frontmatter.

```bash
git show -s --format='%h %s' 2cd99c2d9099261dac37024d172d02c13928eb0f
```

```output
2cd99c2 feat: stage a safe Miro MCP skill for agents
```

```bash
grep -n -E 'user_who_am_i|full board URL|Frame scoping|Write safety|canvas_update_from_svg|data-miro-id|One team per connection|2,000|10,000|opencode mcp logout miro|revoke the grant' lima/agent-skills/miro/SKILL.md
```

```output
17:- Run `user_who_am_i` before any other Miro tool call.
23:- Every Miro prompt needs a full board URL, for example
28:- Do not guess a board ID or URL. Ask the user for the full board URL when it
31:## Frame scoping
38:## Write safety
46:## `canvas_update_from_svg` is destructive
48:- This tool matches existing items by `data-miro-id`.
51:- Confirm that every item to keep has a `data-miro-id` in the document.
59:## One team per connection
69:- The Miro MCP server allows 2,000 tool calls per day on Business plans.
70:- The limit is 10,000 tool calls per day on Enterprise plans.
84:- Ask the user to run `opencode mcp logout miro` inside the VM to remove the
87:- `opencode mcp logout miro` removes only the local credential. It does not
88:  revoke the grant. To revoke the grant, ask the user to revoke the
```

```bash
sed -n '263,276p' lima/provision-user.sh
```

```output
# VM-owned skills are staged after the host mount and win at their own names.
for skill in devbox-tools miro; do
  skill_src="$DEVBOX_REPO/lima/agent-skills/$skill"
  skill_dst="$HOME/.agents/skills/$skill"
  if [[ ! -d "$skill_src" ]]; then
    echo "devbox: VM-owned skill source is missing: $skill_src" >&2
    exit 1
  fi
  if tree_differs "$skill_src" "$skill_dst"; then
    rm -rf -- "$skill_dst"
    cp -R "$skill_src" "$skill_dst"
  fi
done

```

```bash
grep -n 'agents/skills/miro' lima/probe-readiness.sh lima/devbox.yaml
```

```output
lima/probe-readiness.sh:241:test -r "$HOME/.agents/skills/miro/SKILL.md" \
lima/devbox.yaml:430:      test -r "$HOME/.agents/skills/miro/SKILL.md" \
```

The test command below strips the elapsed time suffix so `showboat verify`
output stays deterministic.

```bash
set -o pipefail
UV_PROJECT_ENVIRONMENT="$HOME/.venvs/my-sandbox-issue-559" \
  uv run --extra test pytest tests/unit/test_miro_skill.py -q \
  | sed -E "s/ in [0-9.]+s$//"
```

```output
.......................................                                  [100%]
39 passed
```

```bash
UV_PROJECT_ENVIRONMENT="$HOME/.venvs/my-sandbox-issue-559" \
  uv run --extra test python -c '
import pathlib, re, yaml
text = pathlib.Path("lima/agent-skills/miro/SKILL.md").read_text(encoding="utf-8")
fm = yaml.safe_load(re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL).group(1))
print("name:", fm["name"])
print("description:", fm["description"].strip())
'
```

```output
name: miro
description: Use this skill for Miro board work through the Miro MCP server: reading or editing Miro boards, opening a board URL, scoping work to a frame, or doing widget, scrum, or table work on a board.
```

## Fresh VM evidence

This section presents recorded validation evidence from a fresh L2 VM run. Do
not treat these lines as commands that re-run from this document. The run
tested rebased commit `1828d96` (on `origin/main` `c05fc3c`, which merged #558)
in Lima instance `my-sandbox-l2-559-20261203141132`. This replaces the
superseded pre-rebase `4f75d49` evidence.

The rebased tree includes the L2 credential guard from #558. Readiness step
4/6 checks both the #558 credential guard and the #559 `miro` skill. Cleanup
deleted the L2 instance after the run. The full transcript resides in
`/tmp/opencode/issue-559-l2-validation-1828d96.log`.

```output
commit=1828d96c28754f5cf06e6063dbcc25ed15ac138a
base=c05fc3cfe133c4dc31b7977c891e36afef6bbddc
launched instance=my-sandbox-l2-559-20261203141132 pid=213071 epoch=1796325092
time="2026-12-03T14:19:06-05:00" level=info msg="READY. Run `limactl shell my-sandbox-l2-559-20261203141132` to open the shell."
=== echo hello ===
hello
=== guest vm-level ===
L2
=== skill file present ===
SKILL_FILE_PRESENT
=== required strings (whitespace-normalized) ===
OK_NORMALIZED: full board URL
OK_NORMALIZED: ?moveToWidget=
OK_NORMALIZED: more than a few hundred widgets
OK_NORMALIZED: Do not fetch the whole board first
OK_NORMALIZED: ## Write safety
OK_NORMALIZED: canvas_update_from_svg
OK_NORMALIZED: data-miro-id
OK_NORMALIZED: does not revoke the grant
normalized_check_rc=0
=== guest skill sha256 ===
e11f2b9ee27531a09d1389f431341916721a401ec12aa8ae1f3f52b341029eb7  /home/jstrunk.guest/.agents/skills/miro/SKILL.md
=== staged host sha256 ===
e11f2b9ee27531a09d1389f431341916721a401ec12aa8ae1f3f52b341029eb7  /var/tmp/my-sandbox-l2.PhdNGBr6/home/src/my-sandbox/lima/agent-skills/miro/SKILL.md
=== worktree sha256 ===
e11f2b9ee27531a09d1389f431341916721a401ec12aa8ae1f3f52b341029eb7  /home/jstrunk/src/github.com/JohnStrunk/my-sandbox/.worktrees/issue-559-miro-skill/lima/agent-skills/miro/SKILL.md
=== #558 credential guard: miro-credential-status.sh --require-absent ===
miro-credential-status: database=absent rows=0
credential_guard_rc=0
DB_ABSENT
CREDENTIAL_GUARD_RESULT=pass
=== cleanup ===
CLEANUP_DELETE_STATUS=0
CLEANUP_RESULT=clean
```

## Evidence and verification

Each verification step below reports its own scope and result. The branch was
rebased onto `origin/main` `c05fc3c` (PR #566), producing feature commit
`2cd99c2`.

- Unit tests: `1,048` unit tests passed via `pytest tests/unit -q` with
  `UV_PROJECT_ENVIRONMENT="$HOME/.venvs/my-sandbox-issue-559"`.
- Ruff lint: `ruff check .` passed with no errors.
- Ruff format: `ruff format --check .` passed (`81 files already formatted`).
- Shell syntax: `bash -n lima/provision-user.sh` passed.
- Shellcheck and pre-commit: `shellcheck --external-sources` passed on
  `lima/provision-user.sh` and `lima/probe-readiness.sh`, and
  `pre-commit run --files ...` passed on all 10 changed files.
- Independent review: verdict `Approve`.
- Fresh L2 provisioning: `limactl start` completed in `7m34s` (`14:11:32` to
  `14:19:06`) with readiness `READY`. The #558 credential guard passed
  (`database=absent rows=0`, `CREDENTIAL_GUARD_RESULT=pass`), and cleanup
  reported `CLEANUP_RESULT=clean`.

## Reproduce and clean up

Follow the fresh-L2 provisioning recipe in [`AGENTS.md`](../AGENTS.md) to
reproduce the VM validation. That recipe stages a clean snapshot with
`copy_repository_for_vm()`, uses an isolated `HOME` and `LIMA_HOME`, and mounts
the source read-only. It then boots with `--param VmLevel=L2`, checks
`echo hello`, and deletes the instance and task root on exit.

A normal VM restart does not update the embedded provisioner. Existing devbox
VMs must run `devbox --recreate` to adopt the staged `miro` skill. Recreation
loses VM-local state.

## Limitations

- No live Miro OAuth flow ran during validation.
- No Miro board read or write ran.
- The credential-free unit tests and fresh-L2 check prove the staged file path,
  YAML frontmatter, and skill content, not a live Miro MCP session.
- Neither the Miro-side revocation UI nor Miro board-history recovery ran
  during validation.
