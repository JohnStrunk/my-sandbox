# Issue 595: Fix fresh devbox provisioning (semble and tokenizers)

<!-- Captured with Showboat 0.6.1 on 2026-12-16 -->
<!-- showboat-id: 34c7d3b5-dd98-451d-967d-bc32927009e4 -->

## Why and what changed

A fresh full devbox provision aborted in the tools step
(issue #595). The toolbuilder runs `uv tool install` for semble
0.7.3, which pulls in model2vec 0.10.x; that model2vec declares
`tokenizers>=0.20` with no upper bound. On 2026-12-15 tokenizers
1.0.0 shipped, and the fresh venv then crashed at model load:
`AttributeError: 'tokenizers.Tokenizer' object has no attribute
'get_vocab'` (model2vec/model.py). The provision aborts before
writing the system-provision and toolchain-manifest stamps, which
cascades into an unready, DEGRADED instance.

The fix in lima/provision-tools.sh:

- The semble install command gains `--with 'tokenizers<1.0'`, so the
  joint resolution picks tokenizers 0.x (verified: 0.23.3).
- The reinstall guard now also probes the installed venv's
  tokenizers version. A venv built during the break window holds
  tokenizers 1.0.0 while `semble-bin --version` still reports
  0.7.3, so the version guard alone would never repair it. The
  probe exits 0 only for tokenizers below 1.0; a missing
  interpreter or a failed probe forces a reinstall (fail closed).
  The probe runs only when the version matches.
- No change to lima/tool-versions.json (semble stays 0.7.3), no semble
  bump (no released semble/model2vec supports tokenizers 1.0).

Verification: unit tests (1069 passing), a throwaway-HOME repair
simulation (broken venv -> probe exit 1 -> repair -> probe exit 0 ->
search returns JSON), and three full fresh-L2 provisions from the
active checkout (tools step green, stamps written, semble search OK,
tokenizers 0.23.3, semble 0.7.3).

```bash
git diff --stat origin/main
```

```output
 lima/provision-tools.sh           |  16 +++++-
 tests/unit/test_lima_toolchain.py | 112 ++++++++++++++++++++++++++++++++++++++
 2 files changed, 126 insertions(+), 2 deletions(-)
```

```bash
sed -n "251,276p" lima/provision-tools.sh
```

```output
semble_version="$(manifest_version semble)"
semble_installed="$("$HOME/.local/bin/semble-bin" --version 2>/dev/null \
  | grep -Eo '[0-9]+\.[0-9]+\.[0-9]+' | head -n1 || true)"
# A matching version does not prove a healthy venv. A venv made during
# the tokenizers 1.x window can hold a broken install. Probe the venv
# Python only when the version matches. uv puts tool venvs in
# $HOME/.local/share/uv/tools by default. A missing interpreter or a
# failed probe means broken or unknown, so reinstall.
# tokenizers 1.0 removed Tokenizer.get_vocab; see issue #595.
venv_python="$HOME/.local/share/uv/tools/semble/bin/python"
semble_probe='import sys, tokenizers; sys.exit(0 if tuple(int(p) for p in tokenizers.__version__.split(".")[:2]) < (1, 0) else 1)'
if [[ "$semble_installed" != "$semble_version" ]] \
  || ! "$venv_python" -c "$semble_probe" >/dev/null 2>&1; then
  # Keep tokenizers below 1.0 until semble/model2vec support tokenizers 1.x.
  # semble 0.7.3 pulls in model2vec 0.10.x, which allows tokenizers 1.x.
  echo "devbox: reinstalling semble ${semble_version} (pinned tokenizers<1.0, issue #595)"
  uv tool install --force --with 'tokenizers<1.0' "semble[mcp]==${semble_version}"
  mv -f "$HOME/.local/bin/semble" "$HOME/.local/bin/semble-bin"
fi

rustup_version="$(manifest_version rustup)"
rust_version="$(manifest_version rust)"
case "$(uname -m)" in
  x86_64) rustup_arch=x86_64-unknown-linux-gnu; checksum_arch=amd64 ;;
  aarch64) rustup_arch=aarch64-unknown-linux-gnu; checksum_arch=arm64 ;;
  *) echo "devbox: unsupported architecture for rustup: $(uname -m)" >&2; exit 1 ;;
```

```bash
probe=$(sed -n "s/^semble_probe='\(.*\)'$/\1/p" lima/provision-tools.sh); echo "extracted probe: $probe"; for v in 0.23.3 0.23.0rc1 1.0.0 1.0.0rc6; do d=$(mktemp -d); printf "__version__ = \"%s\"\n" "$v" > "$d/tokenizers.py"; if PYTHONPATH="$d" python3 -S -c "$probe"; then echo "tokenizers $v -> exit 0 (healthy, no reinstall)"; else echo "tokenizers $v -> exit $? (reinstall)"; fi; rm -rf "$d"; done
```

```output
extracted probe: import sys, tokenizers; sys.exit(0 if tuple(int(p) for p in tokenizers.__version__.split(".")[:2]) < (1, 0) else 1)
tokenizers 0.23.3 -> exit 0 (healthy, no reinstall)
tokenizers 0.23.0rc1 -> exit 0 (healthy, no reinstall)
tokenizers 1.0.0 -> exit 1 (reinstall)
tokenizers 1.0.0rc6 -> exit 1 (reinstall)
```

```bash
uv run --extra test pytest tests/unit/test_lima_toolchain.py -q 2>&1 | sed -E "s/ in [0-9.]+s/ in Xs/"
```

```output
....................................................                     [100%]
52 passed in Xs
```

## Fresh-L2 evidence

Two full fresh L2 provisions from the active checkout completed
with the fix, plus a third for the final guard refactor. Isolation:
private task root under /var/tmp, staged copy of the worktree,
source mount read-only, all other mount sources empty dirs or a
sentinel KB, VmLevel=L2, 4 vCPU / 4 GiB / 32 GiB disk:

- Run 1 (pin only): tools step green in ~10 minutes;
  /etc/devbox/vm-level = L2; system-provision.sha256,
  toolchain-manifest.sha256 and tool-provision.sha256 all written;
  guest provisioning.fingerprint written; semble-bin search
  returned JSON for a fixture; venv holds tokenizers 0.23.3;
  semble-bin --version = 0.7.3.
- Run 2 (pin + self-repair guard): provision green in ~4m53s; the
  same checks passed.
- Run 3 (final short-circuit guard, covering the last refactor):
  provision green in ~4m18s; the same checks passed (tokenizers
  0.23.3, semble 0.7.3, search JSON, stamps and fingerprint
  written).

A throwaway-HOME repair simulation on the workstation replicated
the incident state (venv with tokenizers 1.0.0, semble-bin
reporting 0.7.3, probe exit 1), then repaired it with the exact
command the tools step runs, and confirmed the probe exits 0 and
semble-bin search returns JSON afterwards.

The live L1 that hit this issue reports semble-bin 0.7.3 and a
venv with tokenizers 1.0.0 (pre-fix state). After this fix is
merged it is expected to self-repair on the next start: the tools
step re-runs from the live mount, the version guard matches, the
venv probe fails, and the pinned reinstall + prefetch gate run.

Verify with `uvx showboat verify` on this file.
