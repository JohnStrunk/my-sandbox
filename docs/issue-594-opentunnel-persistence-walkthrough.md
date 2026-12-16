# Issue 594: Persist the OpenTunnel remote identity across VM recreate

<!-- Captured with Showboat 0.6.1 on 2026-12-16 -->
<!-- showboat-id: 23d6185b-1018-4b59-8c83-51354fc73aa1 -->

## Why and what changed

`opencode pair --remote` uses an OpenTunnel route. The tunnel identity
(tunnel id, hostname, tunnel token, ECDSA P-256 private key, certificate
chain) was stored in `~/.local/share/opentunnel`, which lived only on the
VM-local disk. Every `devbox --recreate` destroyed it and orphaned the
tunnel, so the phone had to pair again.

This change symlinks `~/.local/share/opentunnel` into the existing
dedicated L1-only host-backed state mount at
`~/.host-config/local/state/devbox-opencode/opentunnel` (mode `0700`).
The identity now survives `devbox --stop`, `devbox --recreate`, and
`devbox --delete`.

Key changes:

- `lima/persist-opentunnel-state.sh` (new): one provisioning step. It
  migrates the contents of a pre-existing VM-local directory (issued and
  `pending.json` shapes, dotfiles and subdirectories, modes preserved)
  into the persistent target, never overwrites non-empty persistent
  state (fails closed and modifies nothing), and creates the symlink.
  Refuse paths modify nothing; migration never deletes data.
- `lima/provision-user.sh`: runs the new script after the OpenCode
  state seed. The provisioning fingerprint gains the new digest as its
  last component (mirrored in `lima/devbox` and `tests/conftest.py`).
- `lima/probe-readiness.sh` and `lima/devbox.yaml`: the readiness probe
  asserts the symlink and the target's mode `0700`.
- `lima/mount-policy.md`, `lima/README.md`: document the symlink, the
  backing mount, the host-visibility exposure (tunnel token, private
  key, certificate chain become host-readable by the mount owner), the
  L2 boundary, and the one-time rescue required on VMs created before
  this change.

Important limit: VMs created before this change embed the previous
provisioning at creation time. A normal start cannot migrate anything
there. Run the one-time rescue once before the first `devbox --recreate`
(see `Recreating the VM` in `lima/README.md`). The rescue command is:
`limactl shell devbox -- bash -s < lima/persist-opentunnel-state.sh`.

The commands below run locally in the worktree with synthetic fixture
data under a scratch HOME. No real identity material is used.

```bash
bash -n lima/persist-opentunnel-state.sh && echo syntax-ok
```

```output
syntax-ok
```

```bash
rm -rf /tmp/opencode/walkthrough-594 && mkdir -p /tmp/opencode/walkthrough-594/home/.host-config/local/state/devbox-opencode /tmp/opencode/walkthrough-594/home/.local/share/opentunnel/default && printf "{\"hostname\":\"demo-tunnel\"}" > /tmp/opencode/walkthrough-594/home/.local/share/opentunnel/default/tunnel.json && printf demo-token > /tmp/opencode/walkthrough-594/home/.local/share/opentunnel/default/token && printf demo-key > /tmp/opencode/walkthrough-594/home/.local/share/opentunnel/default/private-key.pem && chmod 600 /tmp/opencode/walkthrough-594/home/.local/share/opentunnel/default/private-key.pem && HOME=/tmp/opencode/walkthrough-594/home bash lima/persist-opentunnel-state.sh && echo "persist: exit 0" && cd /tmp/opencode/walkthrough-594/home && echo "link -> $(readlink .local/share/opentunnel)" && echo "mode target: $(stat -c %a .host-config/local/state/devbox-opencode/opentunnel)" && echo "mode key: $(stat -c %a .host-config/local/state/devbox-opencode/opentunnel/default/private-key.pem)" && cat .host-config/local/state/devbox-opencode/opentunnel/default/tunnel.json; echo
```

```output
persist: exit 0
link -> /tmp/opencode/walkthrough-594/home/.host-config/local/state/devbox-opencode/opentunnel
mode target: 700
mode key: 600
{"hostname":"demo-tunnel"}
```

```bash
rm -- /tmp/opencode/walkthrough-594/home/.local/share/opentunnel && mkdir /tmp/opencode/walkthrough-594/home/.local/share/opentunnel && printf vm-local-attempt > /tmp/opencode/walkthrough-594/home/.local/share/opentunnel/tunnel.json && HOME=/tmp/opencode/walkthrough-594/home bash lima/persist-opentunnel-state.sh; echo "conflict exit: $?"; echo "persistent side: $(cat /tmp/opencode/walkthrough-594/home/.host-config/local/state/devbox-opencode/opentunnel/default/tunnel.json)"; echo "vm-local side: $(cat /tmp/opencode/walkthrough-594/home/.local/share/opentunnel/tunnel.json)"
```

```output
devbox: both '/tmp/opencode/walkthrough-594/home/.host-config/local/state/devbox-opencode/opentunnel' (persistent, non-empty) and '/tmp/opencode/walkthrough-594/home/.local/share/opentunnel' (VM-local) exist; refusing to merge automatically
devbox: move the VM-local directory aside or clear the persistent target manually, then retry
conflict exit: 1
persistent side: {"hostname":"demo-tunnel"}
vm-local side: vm-local-attempt
```

```bash
rm -rf /tmp/opencode/walkthrough-594/home/.local/share/opentunnel && ln -sfn /tmp/opencode/walkthrough-594/home/.host-config/local/state/devbox-opencode/opentunnel /tmp/opencode/walkthrough-594/home/.local/share/opentunnel && HOME=/tmp/opencode/walkthrough-594/home bash lima/persist-opentunnel-state.sh && echo "re-run: exit 0 (idempotent)"
```

```output
re-run: exit 0 (idempotent)
```
