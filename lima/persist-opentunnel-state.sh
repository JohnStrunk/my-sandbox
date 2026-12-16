#!/bin/bash
# Persist the OpenTunnel remote identity across VM stop/start and recreate.
#
# ~/.local/share/opentunnel is VM-local, so a recreated VM loses the issued
# tunnel identity (tunnel id, hostname, token, ECDSA private key, certs) and
# the paired Android app breaks. This script links that directory into the
# dedicated L1-only persistent state mount at
# ~/.host-config/local/state/devbox-opencode/opentunnel instead.
#
# Migration never deletes data: the contents of a real VM-local directory are
# moved into the persistent target (dotfiles included) before the symlink is
# created. If the
# persistent target already holds anything and a real VM-local directory also
# exists, provisioning fails closed and neither side is modified.
set -euo pipefail

state_root="$HOME/.host-config/local/state/devbox-opencode"
target="$state_root/opentunnel"
share_dir="$HOME/.local/share"
link="$share_dir/opentunnel"

# If any step fails unexpectedly (for example, a 9p I/O error partway through
# a cross-device move), point the operator at the recovery path instead of
# failing with a bare coreutils error. Nothing in this script deletes data.
on_err() {
  echo "devbox: OpenTunnel identity setup did not complete; nothing was deleted." >&2
  echo "devbox: inspect '$link' and '$target' before changing anything; move remaining" >&2
  echo "devbox: VM-local contents into '$target' (or move them aside), then re-run provisioning." >&2
}
trap on_err ERR

if [[ ! -d "$state_root" || -L "$state_root" ]]; then
  echo "devbox: dedicated OpenCode state mount is missing at '$state_root'; recreate the VM" >&2
  exit 1
fi
if [[ -L "$target" ]]; then
  echo "devbox: '$target' is a symlink; expected a real directory in the dedicated mount" >&2
  exit 1
fi
mkdir -p "$target"
mkdir -p "$share_dir"

# Inspect the target before any data change, so every refuse path leaves the
# stored data and the VM-local entry untouched. The mkdir -p calls above can
# create empty directories before a refuse; they never change existing entries.
target_entries=""
if ! target_entries="$(ls -A "$target")"; then
  echo "devbox: cannot inspect '$target'" >&2
  exit 1
fi

# Never overwrite non-empty persistent state; refuse before changing modes,
# links, or contents.
if [[ -d "$link" && ! -L "$link" && -n "$target_entries" ]]; then
  echo "devbox: both '$target' (persistent, non-empty) and '$link' (VM-local) exist; refusing to merge automatically" >&2
  echo "devbox: move the VM-local directory aside or clear the persistent target manually, then retry" >&2
  exit 1
fi

# A symlink is either already correct (idempotent) or never touched.
if [[ -L "$link" ]]; then
  if [[ "$(readlink "$link")" == "$target" ]]; then
    exit 0
  fi
  echo "devbox: '$link' is a symlink to '$(readlink "$link")', expected '$target'; leaving it unchanged" >&2
  exit 1
fi

# A non-directory, non-symlink at the link path is never touched.
if [[ -e "$link" && ! -d "$link" ]]; then
  echo "devbox: '$link' exists and is not a directory or symlink; leaving it unchanged" >&2
  exit 1
fi

chmod 700 "$target"

if [[ -d "$link" ]]; then
  shopt -s dotglob nullglob
  items=("$link"/*)
  if (( ${#items[@]} > 0 )); then
    mv -- "${items[@]}" "$target/"
  fi
  rmdir -- "$link"
fi

ln -sfn "$target" "$link"

# The link text must equal the target. (The target is a real directory in the
# dedicated mount: that is checked above, and the caller's findmnt check and
# the readiness probe verify the mount itself.)
if [[ "$(readlink "$link")" != "$target" ]]; then
  echo "devbox: '$link' does not resolve to '$target' after setup" >&2
  exit 1
fi
