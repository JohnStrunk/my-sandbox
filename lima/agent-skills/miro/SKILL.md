---
name: "miro"
description: >
  Use this skill for Miro board work through the Miro MCP server: reading or
  editing Miro boards, opening a board URL, scoping work to a frame, or doing
  widget, scrum, or table work on a board.
---

# Miro MCP

The devbox overlay always enables the remote Miro MCP server `miro` at
`https://mcp.miro.com/` with OAuth. Use this skill before any Miro task.
Default to read-only behavior.

## Identity first

- Run `user_who_am_i` before any other Miro tool call.
- Confirm that the identity is the user's and matches the task.
- Prefer read operations. Do not call write tools unless the task needs them.

## Board reference

- Every Miro prompt needs a full board URL, for example
  `https://miro.com/app/board/<BOARD_ID>=/`.
- A scoped URL with `?moveToWidget=<id>` also works and selects one widget or
  frame.
- Miro MCP has no search-by-name tool for agents.
- Do not guess a board ID or URL. Ask the user for the full board URL when it
  is missing.

## Frame scoping

- Scope reads to one frame once a board has more than a few hundred widgets.
- Use a `?moveToWidget=<frame-id>` URL to target that frame.
- Do not fetch the whole board first. Read the frame, then widen the scope
  only if the task needs it.

## Write safety

- The OAuth token can create, update, and delete board items.
- Create or delete items only on a scratch board or on a board the user
  explicitly approved.
- Ask the user before destructive work. This includes deletes, overwrites,
  and bulk updates.

## `canvas_update_from_svg` is destructive

- This tool matches existing items by `data-miro-id`.
- It deletes items that the new document does not contain.
- Treat it as destructive. Inspect the input SVG document first.
- Confirm that every item to keep has a `data-miro-id` in the document.

## Recovery

- Miro board history is the recovery path.
- Do not treat a deletion as final.
- Tell the user that board history can restore deleted items.

## One team per connection

- One connection is bound to one Miro team.
- A second authorization replaces the first.
- The error reads "This board belongs to a different team than your current
  authorization."
- Do not re-authenticate to switch teams without asking the user first.

## Daily caps

- The Miro MCP server allows 2,000 tool calls per day on Business plans.
- The limit is 10,000 tool calls per day on Enterprise plans.
- Avoid loops and bulk reads. Batch where the tools allow it.

## Tool names changed in 2026

- The `context_*`, `layout_*`, `diagram_*`, and `doc_*` tools were removed.
- Most `table_*` tools were also removed.
- Use the currently advertised tools only.
- Do not assume a removed tool exists. Check the advertised tool list.

## Authentication and logout

- Ask the user to run `opencode mcp auth miro` inside the VM to sign in.
  Sign-in completes in the host browser. Do not sign in for the user.
- Ask the user to run `opencode mcp logout miro` inside the VM to remove the
  stored credential. Do not change the shared credential without the user's
  consent.
- `opencode mcp logout miro` removes only the local credential. It does not
  revoke the grant. To revoke the grant, ask the user to revoke the
  authorization in the Miro account settings.
- Never run OpenCode against the shared database from the host or with
  `--standalone`.

## Data handling

- Red Hat classifies Miro as RH-Restricted (+PII).
- Do not send board content or PII to unrelated tasks.
- Use board content only for the task the user asked for.

## Fallback

- If sign-in fails or the server is unavailable, use the Miro web UI or ask
  the user.
- Miro has no API token, CLI, or local stdio server. Do not try to script one.
