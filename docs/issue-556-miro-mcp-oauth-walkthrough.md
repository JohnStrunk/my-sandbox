# Issue 556: Miro MCP OAuth in the Lima VM

**Update (issue 557):** The generated devbox overlay
(`lima/opencode_config.py`) now always defines `miro` with OAuth and default
scopes. The manual global-config steps in this document are historical for the
issue 556 trial. If you added a global `miro` entry during the trial, remove it
from both `~/.config/opencode/opencode.json` and
`~/.config/opencode/opencode.jsonc`, then restart the managed service. The
overlay now supplies the entry. Follow the current procedure in
[`lima/README.md`](../lima/README.md#miro-mcp-with-oauth).

Why: Issue #556 asked whether OpenCode in the L1 devbox VM can complete OAuth
sign-in with Miro MCP (`https://mcp.miro.com/`). Miro MCP requires OAuth
instead of an API key.

Trial summary: We tested OpenCode v2.3.2 inside an L1 devbox guest on Fedora 44
with a browser on the host machine. Both trial phases used isolated scratch
`HOME` directories (such as `/tmp/opencode/miro-trial/home`) so the
host-shared `~/.local/share/opencode` database stayed untouched. Phase 1 used
`--standalone` to measure port forwarding, config schema, Dynamic Client
Registration (DCR), sign-in, credential reuse, and Miro board edits. Phase 2
tested a real managed OpenCode service in a scratch `HOME` to measure
service-owned callbacks, session credential reuse, global config, project
config, and non-git directories.

What changed in issue 556: That change added documentation only. It created
this walkthrough and added a subsection to
[`lima/README.md`](../lima/README.md). Issue 556 did not change the runtime
overlay generator (`lima/opencode_config.py`), which did not define a `miro`
server during the trial.

Historical trial procedure: During the trial, users added the `miro` entry to
host-shared `~/.config/opencode/opencode.jsonc`, restarted the managed OpenCode
service, and authenticated with Miro from the VM.

Decision: **Adopt.** The OAuth flow completed, and later sessions reused the
stored credential through both `--standalone` and the managed service. Lima
forwarded the guest callback port to the host, so the flow required no manual
URL paste. Miro granted full scopes including `boards:write`, and the write
plus delete test succeeded. At the end of the trial, the planned next step was a
devbox overlay entry so users would not each edit the shared global config.
Issue 557 later added `miro` to the overlay as an always-on server.

## Environment and isolation

The trial ran in this environment:

- Guest: L1 devbox VM on Fedora 44 with OpenCode `v2.3.2`.
- Host: Web browser on the host machine.
- Remote server: `https://mcp.miro.com/`, which reported `serverInfo` name
  `"Miro MCP"`, version `3.4.6`, and `20` tools.
- Scratch `HOME`: Isolated directories such as `/tmp/opencode/miro-trial/home`
  in Phase 1 and a separate scratch `HOME` in Phase 2.

Phase 1 ran `--standalone` commands because that scratch `HOME` had no managed
service. Phase 2 started a scratch managed service and ran commands without
`--standalone`. Do not use `--standalone` for normal work against the shared
database.

## Lima loopback port forwarding

Lima forwarded the guest loopback listener on port `38471` to the host. We
started a probe HTTP server on `127.0.0.1:38471` in the guest and opened
`http://127.0.0.1:38471/` from the host browser.

```shell
python3 -m http.server 38471 --bind 127.0.0.1
```

The host browser received the probe marker from `http://127.0.0.1:38471/`.
Based on that probe, Phase 1 selected `38471` as `callback_port`. We stopped
the probe server before running the auth command because it occupies the
callback port.

## Config field name (`callback_port` vs `callbackPort`)

OpenCode `v2.3.2` reads `mcp.servers.<name>.oauth` with snake_case
`callback_port`. With the legacy V1 camelCase field `callbackPort` under
`mcp.servers`, OpenCode ignored the setting and bound a random ephemeral port
(`40653`). With snake_case `callback_port` set to `38471`, OpenCode built a
`redirect_uri` on port `38471`.

The trial used this JSONC structure for `miro`:

```jsonc
"mcp": {
  "servers": {
    "miro": {
      "type": "remote",
      "url": "https://mcp.miro.com/",
      "oauth": {
        "callback_port": 38471
      }
    }
  }
}
```

## Dynamic Client Registration and sign-in

In the Phase 1 scratch `HOME`, the trial ran:

```shell
opencode mcp auth miro --standalone
```

Dynamic Client Registration (DCR) succeeded on the first attempt. The stored
credential metadata recorded these registered client fields (this record omits
the 36-character `client_id`):

```text
client_name: "opencode"
redirect_uris: ["http://127.0.0.1:38471/callback", "http://localhost:38471/callback"]
token_endpoint_auth_method: "none"
grant_types: ["authorization_code", "refresh_token"]
response_types: ["code"]
scope: "boards:read boards:write openid email"
```

The authorization-server metadata listed `token_endpoint_auth_methods_supported`
as `["client_secret_post", "client_secret_basic"]` without `"none"`. The
DCR-issued public client used `"none"` anyway, and PKCE `S256` succeeded. That
metadata difference did not block the flow.

The authorization URL included `scope` `"boards:read boards:write openid email"`
and `resource` `"https://mcp.miro.com/"`. After sign-in in the host browser,
the browser redirected to the guest callback listener and the CLI printed:

```output
Connected to miro
Done
```

The flow required no manual URL paste, so the trial did not test the manual
paste path. OpenCode v2.3.2 includes a manual paste prompt (`"If the browser
can't reach this machine, paste the URL it was redirected to"`), which requires
a TTY on `stdin` and `stdout`. In a non-TTY background run, no paste prompt
appeared, and the callback path still completed.

## Granted scope and credential reuse

The granted scope was `"boards:read boards:write openid email"`, which includes
`boards:write`. We measured the server version and tool count with the MCP
initialize response and `tools/list`. We measured the credential table,
integration ID, and expiry with SQLite queries.
OpenCode persisted the credential in its SQLite database at
`~/.local/share/opencode/opencode.db` (under the active scratch `HOME`), table
`credential`:

- Row label: `"miro"`
- Integration ID: `mcp_512f1d4d8323eaa9` (for name `"miro"` and URL
  `"https://mcp.miro.com/"`)
- Stored fields: access token, refresh token, and an expiry about 53 minutes
  after issuance (access token and refresh token values omitted)

A second OpenCode process (`opencode run --standalone ...`) in the same scratch
`HOME` called the `miro` tool `user_who_am_i`. It received a user ID with no
authentication prompt, proving credential reuse across `--standalone` processes.

## Managed-service validation

Phase 2 tested a real managed OpenCode service in an isolated scratch `HOME`
without `--standalone`:

- **Service-owned callback listener:** We emulated the devbox overlay with
  `OPENCODE_CONFIG_CONTENT` defining `miro` (`callback_port: 38472`) and
  started a scratch managed service. Phase 2 used `38472` to avoid the Phase 1
  listener, and any free forwarded port works. Running `opencode mcp auth miro`
  without `--standalone` printed the authorization URL and waited. `ss -ltnp`
  showed the callback listener on `127.0.0.1:38472` owned by the OpenCode
  service process (`opencode.exe`), not by the CLI process. The host browser
  reached it with no paste step, and the CLI printed `Connected to miro` and
  `Done`.
- **Managed-service status and credential reuse:** `opencode mcp list` then
  printed `✓ miro  connected`. A new session in that service (`opencode run -m
  ... "use miro user_who_am_i"` without `--standalone`) called
  `miro.user_who_am_i` with no authentication prompt and got a user ID.
- **Global config file only:** We repeated the test using only
  `~/.config/opencode/opencode.json` in the scratch `HOME`, with no
  `OPENCODE_CONFIG_CONTENT` and no `--standalone`. `opencode mcp auth miro`
  found `miro` and started the authorization flow on the same callback port.
  After a service restart, a new `opencode run` session called
  `miro.user_who_am_i` and succeeded. In that same state, `opencode mcp list`
  printed `No MCP servers configured`. `opencode mcp list` can under-report
  servers from the global config file, so a tool call in a session is the
  authoritative test.
- **Overlay plus global config merge:** We also started a scratch managed
  service with an `OPENCODE_CONFIG_CONTENT` overlay that did not define `miro`,
  while `~/.config/opencode/opencode.json` did define `miro`. A new `opencode
  run` session (without `--standalone`) called `miro.user_who_am_i`
  successfully. The devbox overlay and global config merge for sessions, even
  though `opencode mcp list` still printed `No MCP servers configured` in that
  state.

## Write and delete test on an approved board

The Miro MCP server exposes `20` tools and provides no board-delete tool. To
avoid leaving an orphan board, the trial used an existing user-approved scratch
board (`https://miro.com/app/board/<BOARD_ID>=/`).

1. `canvas_create_from_svg` returned success with `created_count` `2` (one
   `rect` widget and one `text` widget) and `data-miro-id` values
   `3458764692386786057` and `3458764692386786058`.
2. `canvas_read_as_svg` with both `widget_ids` returned both items.
3. `canvas_update_from_svg` with both elements marked `data-deleted="true"` and
   their `data-miro-id` values returned `"Applied diff: 0 created, 0 updated,
   2 deleted"` with `failed_items` empty.
4. `canvas_read_as_svg` afterward returned neither ID, and `content_search` for
   the item text returned no hits.

## Observed failure modes

The trial measured these exact failure and CLI behaviors:

- **Occupied callback port:** When port `38471` was in use, `opencode mcp auth`
  exited `1` with this output:

  ```output
  ■  Authentication failed
  ■  Failed to start server. Is port 38471 in use?
  ```

- **Global config under-reported by `mcp list`:** With `miro` defined only in
  global `~/.config/opencode/opencode.json`, `opencode mcp list` printed
  `No MCP servers configured` even while `opencode mcp auth miro` and session
  tool calls worked.
- **Non-git working directory:** In this trial, `opencode mcp list` printed
  `No MCP servers configured` in a directory that was not a git repository,
  even when the configuration was valid. Do not rely on `opencode mcp list` to
  prove the configuration.
- **Project `opencode.json` ignored in git worktree:** A project-level
  `opencode.json` defining `miro` did not appear to the managed service in a
  git worktree. `opencode mcp list` still showed only `✓ context7`,
  `✓ semble`, and `✓ the-source`. Do not use a project `opencode.json` to add
  `miro` for the managed service.
- **Standalone `list` and `logout`:** With `miro` defined in the project
  `opencode.json`, `opencode mcp list --standalone` printed `No MCP servers
  configured`, and `opencode mcp logout miro --standalone` printed `Error: MCP
  server not found: miro`.
- **Managed service `list` in the main checkout:** Running plain
  `opencode mcp list` against the managed service in the real `HOME` (main
  checkout) printed only the three overlay servers:

  ```output
  ✓ context7 connected
  ✓ semble connected
  ✓ the-source connected
  ```

- **Managed service `logout`:** Running plain `opencode mcp logout miro`
  against the managed service printed:

  ```output
  Removed OAuth credentials for miro
  ```

  The `credential` table row count in the scratch database, which held only the
  `miro` row, fell to `0`.
- **Re-running `auth` in non-TTY mode:** Running `opencode mcp auth miro` a
  second time in a non-TTY run started a fresh authorization instead of reusing
  the stored credential. Do not expect the TTY-mode prompt (`"already has
  valid credentials"`) in non-TTY mode.

## Integration caveats and credential storage

During the issue 556 trial, the devbox runtime overlay
(`lima/opencode_config.py`) did not define `miro`. OpenCode reads both
`~/.config/opencode/opencode.json` and `~/.config/opencode/opencode.jsonc`.
Phase 2 tested `.json`, and the historical trial procedure below used `.jsonc`.
Adding `miro` to the host-shared global config worked while the trial overlay
was present, because sessions merge both configs. Adding a `miro` entry to
`lima/opencode_config.py` was noted as a follow-up (implemented in issue 557)
so users do not each edit the shared global config. Do not use a project-level
`opencode.json` for `miro`, because the managed service in a git worktree did
not expose a project-configured `miro` server.

OpenCode stores OAuth credentials in `~/.local/share/opencode/opencode.db`.
That directory is a host-shared, host-readable mount where the L1 service is
the single writer. The Miro credential is therefore stored in host-visible
OpenCode state. Run auth, sessions, and logout only inside the VM. Do not run
OpenCode on the host against the shared database. Run
`opencode mcp logout miro` inside the VM to delete the local credential. Do not
use `--standalone`
against the shared database because it "runs a private server instead of the
background service", and that server uses the same database.

## Historical procedure for VM users (issue 556)

These steps were the manual global-config procedure during the issue 556 trial.
See [`lima/README.md`](../lima/README.md#miro-mcp-with-oauth) for the current
always-on overlay procedure. Run auth, sessions, and logout only inside the VM,
and never run OpenCode on the host against the shared database:

1. Back up `~/.config/opencode/opencode.jsonc` before you edit it. Add the
   `miro` server block with snake_case `callback_port` (`38471`). Because this
   file is host-shared, the host also sees the entry:

   ```jsonc
   "mcp": {
     "servers": {
       "miro": {
         "type": "remote",
         "url": "https://mcp.miro.com/",
         "oauth": {
           "callback_port": 38471
         }
       }
     }
   }
   ```

2. Verify that port `38471` is free in the VM and on the host before auth. If
   another host process uses that port, choose another free port and update
   `callback_port`.
3. From the host, stop the managed OpenCode service. Start it again so it loads
   the updated configuration. Stopping the service interrupts active sessions,
   and `devbox opencode` starts the TUI:

   ```shell
   devbox bash -lc 'opencode service stop'
   devbox opencode
   ```

4. Open a second host terminal, enter a `devbox` shell in the VM, and run the
   OAuth command without `--standalone`:

   ```shell
   opencode mcp auth miro
   ```

5. Open the printed authorization URL in the host browser. Approve access.
   Wait for the redirect to `http://127.0.0.1:38471/callback`. Verify that the
   CLI prints `Connected to miro` and `Done`.
6. Verify access in an OpenCode session. Calling `user_who_am_i` proves only
   identity and credential reuse. To prove write access, create an item on a
   scratch board with `canvas_create_from_svg`, then delete it with
   `canvas_update_from_svg` and `data-deleted="true"`, and verify that
   `canvas_read_as_svg` returns no item ID. See the write test section
   above for the measured example. `opencode mcp list` may under-report servers
   from the global config file.
7. Inside the VM, delete the local credential from
   `~/.local/share/opencode/opencode.db` when no longer needed:

   ```shell
   opencode mcp logout miro
   ```

   You can also revoke the authorization in your Miro account settings if you
   want to revoke the grant.
