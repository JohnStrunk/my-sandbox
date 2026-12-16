#!/bin/bash
# User provisioning for the devbox Lima VM. Runs on every start after mounts.
set -euo pipefail

DEVBOX_REPO="${PARAM_RepoPath:-}"
DEVBOX_SRC_ROOT="${PARAM_SrcPath:-}"
if [[ "$DEVBOX_SRC_ROOT" != /* || ! -d "$DEVBOX_SRC_ROOT" ]]; then
  echo "devbox: SrcPath must be the absolute guest-visible ~/src mount" >&2
  exit 1
fi
if [[ "$DEVBOX_REPO" != /* || ! -r "$DEVBOX_REPO/lima/tool-versions.json" ]]; then
  echo "devbox: RepoPath must be an absolute path to the my-sandbox checkout" >&2
  exit 1
fi
repo_prefix="${DEVBOX_SRC_ROOT%/}/"
case "$DEVBOX_REPO/" in
  "$repo_prefix"*) ;;
  *) echo "devbox: RepoPath must be inside SrcPath" >&2; exit 1 ;;
esac
MANIFEST="$DEVBOX_REPO/lima/tool-versions.json"
if ! cmp -s "$MANIFEST" /var/lib/devbox-vm/tool-versions.json; then
  echo "devbox: tool manifest changed during provisioning; restart the VM" >&2
  exit 1
fi
MANIFEST=/var/lib/devbox-vm/tool-versions.json
TOOL_BUILDER_HOME=/var/lib/devbox-toolbuilder
export CARGO_HOME="$HOME/.cargo"
export RUSTUP_HOME="$TOOL_BUILDER_HOME/.rustup"
KREW_ROOT="${KREW_ROOT:-$HOME/.krew}"
export KREW_ROOT
export PATH="$KREW_ROOT/bin:$HOME/.local/bin:$CARGO_HOME/bin:$TOOL_BUILDER_HOME/.local/bin:$TOOL_BUILDER_HOME/.cargo/bin:/usr/local/node/bin:/usr/local/go/bin:$PATH"
export UV_CACHE_DIR="$HOME/.cache/uv"
export GOPATH="$HOME/.cache/go"
export GOCACHE="$GOPATH/build-cache"
export PATH="$GOPATH/bin:$PATH"
export HF_HOME="$TOOL_BUILDER_HOME/.cache/semble/huggingface"
export SEMBLE_CACHE_LOCATION="$HOME/.cache/semble/index"
export PLAYWRIGHT_BROWSERS_PATH="$TOOL_BUILDER_HOME/.cache/ms-playwright"
export PLAYWRIGHT_MCP_BROWSER=chromium

manifest_agent_skill() {
  local tool="$1" field="$2"
  jq -er --arg tool "$tool" --arg field "$field" \
    '.tools[$tool].agent_skill[$field]' "$MANIFEST"
}

manifest_version() {
  local tool="$1" version
  version="$(jq -er --arg tool "$tool" '.tools[$tool].version' "$MANIFEST")"
  if [[ ! "$version" =~ ^v?[0-9]+(\.[0-9]+){1,3}([+-][A-Za-z0-9.]+)?$ ]]; then
    echo "devbox: invalid version for manifest tool '$tool'" >&2
    return 1
  fi
  printf '%s\n' "${version#v}"
}

manifest_arch() {
  case "$(uname -m)" in
    x86_64) printf '%s\n' amd64 ;;
    aarch64) printf '%s\n' arm64 ;;
    *) echo "devbox: unsupported architecture: $(uname -m)" >&2; return 1 ;;
  esac
}

manifest_artifact_version() {
  local tool="$1" arch="$2" version artifact_version
  version="$(manifest_version "$tool")"
  artifact_version="$(jq -er --arg tool "$tool" --arg arch "$arch" \
    '.tools[$tool].artifacts[$arch].version' "$MANIFEST")"
  if [[ ! "$artifact_version" =~ ^v?[0-9]+(\.[0-9]+){1,3}([+-][A-Za-z0-9.]+)?$ ]] \
    || [[ "${artifact_version#v}" != "$version" ]]; then
    echo "devbox: invalid or unsynchronized $arch release tag for manifest tool '$tool'" >&2
    return 1
  fi
  printf '%s\n' "$artifact_version"
}

manifest_integrity_fingerprint() {
  local tool="$1" arch="$2" version artifact_version checksum
  version="$(manifest_version "$tool")"
  artifact_version="$(manifest_artifact_version "$tool" "$arch")"
  checksum="$(jq -er --arg tool "$tool" --arg arch "$arch" \
    '.tools[$tool].artifacts[$arch].sha256' "$MANIFEST")"
  if [[ ! "$checksum" =~ ^[0-9a-f]{64}$ ]]; then
    echo "devbox: invalid SHA-256 digest for manifest tool '$tool' ($arch)" >&2
    return 1
  fi
  printf '%s|sha256|%s|%s\n' "$version" "$artifact_version" "$checksum"
}

verify_download() {
  local tool="$1" arch="$2" path="$3" checksum
  checksum="$(jq -er --arg tool "$tool" --arg arch "$arch" \
    '.tools[$tool].artifacts[$arch].sha256' "$MANIFEST")"
  if [[ ! "$checksum" =~ ^[0-9a-f]{64}$ ]]; then
    echo "devbox: invalid SHA-256 digest for manifest tool '$tool' ($arch)" >&2
    return 1
  fi
  printf '%s  %s\n' "$checksum" "$path" | sha256sum -c -
}

copy_if_changed() {
  local source="$1" destination="$2" mode="$3"
  if ! cmp -s "$source" "$destination"; then
    install -D -m "$mode" "$source" "$destination"
  fi
}

tree_differs() {
  local source="$1" destination="$2"
  [[ ! -d "$destination" ]] || ! diff -qr "$source" "$destination" >/dev/null 2>&1
}

# Same-path mounts preserve the absolute paths stored in linked-worktree .git files.
link_shared() {
  local rel="$1" target link
  target=""
  case "$rel" in
    src) target="$DEVBOX_SRC_ROOT" ;;
    .coderabbit) target="$HOME/.host-config/coderabbit" ;;
    .config/*) target="$HOME/.host-config/config/${rel#.config/}" ;;
    .local/share/opencode) target="$HOME/.host-config/local/share/opencode" ;;
    .local/state/opencode)
      target="$HOME/.host-config/local/state/devbox-opencode"
      ;;
    kb) target="$HOME/.host-config/kb" ;;
    *) echo "devbox: unsupported shared path '~/${rel}'" >&2; return 1 ;;
  esac
  findmnt -rn -t 9p,virtiofs -o TARGET | grep -Fxq -- "$target" || target=""
  if [[ -z "$target" ]]; then
    echo "devbox: no mount for '~/${rel}'; skipping symlink" >&2
    return 0
  fi
  link="$HOME/$rel"
  if [[ "$target" == "$link" ]]; then
    return 0
  fi
  if [[ -e "$link" && ! -L "$link" ]]; then
    echo "devbox: '~/${rel}' exists and is not a symlink; leaving it" >&2
    return 0
  fi
  mkdir -p "$(dirname "$link")"
  if [[ -L "$link" && "$(readlink "$link")" == "$target" ]]; then
    return 0
  fi
  ln -sfn "$target" "$link"
}

for rel in \
  .coderabbit \
  .config/acli \
  .config/gcloud \
  .config/gh \
  .config/gws \
  .config/opencode \
  .local/share/opencode \
  .local/state/opencode \
  kb \
  src
do
  link_shared "$rel"
done
if [[ ! -L "$HOME/.local/state/opencode" ]] \
  || [[ "$(readlink "$HOME/.local/state/opencode")" \
    != "$HOME/.host-config/local/state/devbox-opencode" ]]; then
  echo "devbox: OpenCode state path must link to its persistent L1-only mount; recreate the VM" >&2
  exit 1
fi

# Keep the OpenCode state persistent across VM recreation without sharing its
# single-owner registration with the host's OpenCode process. The host state
# mount is read-only and only seeds the dedicated L1 state mount once.
opencode_state_seed="$HOME/.host-config/local/state/opencode-seed"
opencode_state="$HOME/.host-config/local/state/devbox-opencode"
for mount_target in "$opencode_state_seed" "$opencode_state"; do
  findmnt -rn -t 9p,virtiofs -o TARGET | grep -Fxq -- "$mount_target" \
    || { echo "devbox: required OpenCode state mount is missing at '$mount_target'" >&2; exit 1; }
done
chmod 700 "$opencode_state"
python3 "$DEVBOX_REPO/lima/seed-opencode-state.py" \
  "$opencode_state_seed" "$opencode_state"

# Persist the OpenTunnel remote identity (issued shape or in-flight
# pending.json) across stop/start and recreate by linking the VM-local
# directory into the dedicated L1 state mount.
bash "$DEVBOX_REPO/lima/persist-opentunnel-state.sh"

# Keep ~/.agents guest-local. A symlink left by the minimal bootstrap points
# into the host mount; remove only that symlink, never its target contents.
if [[ -L "$HOME/.agents" ]]; then
  rm -- "$HOME/.agents"
fi
mkdir -p \
  "$HOME/.cache/uv" \
  "$HOME/.cache/go/build-cache" \
  "$HOME/.cache/semble/index" \
  "$HOME/.local/share/devbox-toolchain" \
  "$HOME/.local/bin" \
  "$HOME/.cargo/bin" \
  "$HOME/.agents/skills"

# Fingerprint the exact manifest and provisioners used during this start.
system_script_sha256="$(cat /var/lib/devbox-vm/system-provision.sha256)"
user_script_sha256="$(sha256sum "$0" | awk '{print $1}')"
state_seed_script_sha256="$(sha256sum "$DEVBOX_REPO/lima/seed-opencode-state.py" | awk '{print $1}')"
opentunnel_script_sha256="$(sha256sum "$DEVBOX_REPO/lima/persist-opentunnel-state.sh" | awk '{print $1}')"
manifest_sha256="$(sha256sum "$MANIFEST" | awk '{print $1}')"
tool_script_sha256="$(cat /var/lib/devbox-vm/tool-provision.sha256)"
tool_assets_sha256="$(cat /var/lib/devbox-vm/tool-assets.sha256)"
vm_level_script_sha256="$(cat /var/lib/devbox-vm/vm-level-provision.sha256)"
fingerprint="$(printf '%s\n%s\n%s\n%s\n%s\n%s\n%s\n%s\n' \
  "$manifest_sha256" "$system_script_sha256" "$user_script_sha256" \
  "$state_seed_script_sha256" \
  "$tool_script_sha256" "$tool_assets_sha256" "$vm_level_script_sha256" \
  "$opentunnel_script_sha256" \
  | sha256sum | awk '{print $1}')"
fingerprint_file="$HOME/.local/share/devbox-toolchain/provisioning.fingerprint"
previous_fingerprint="$(cat "$fingerprint_file" 2>/dev/null || true)"
if [[ -n "$previous_fingerprint" \
  && "$previous_fingerprint" != "$fingerprint" ]]; then
  echo "devbox: toolchain fingerprint changed; applying updated manifest pins" >&2
fi

# Seed Git identity only when unset; route GitHub remotes through HTTPS/gh.
if [[ -n "${PARAM_GitUserName:-}" ]] \
  && [[ -z "$(git config --global user.name 2>/dev/null || true)" ]]; then
  git config --global user.name "$PARAM_GitUserName"
fi
if [[ -n "${PARAM_GitUserEmail:-}" ]] \
  && [[ -z "$(git config --global user.email 2>/dev/null || true)" ]]; then
  git config --global user.email "$PARAM_GitUserEmail"
fi
if [[ -z "$(git config --global user.name 2>/dev/null || true)" ]] \
  || [[ -z "$(git config --global user.email 2>/dev/null || true)" ]]; then
  echo "devbox: set Git user.name and user.email before committing in the VM" >&2
fi
for ssh_prefix in "git@github.com:" "ssh://git@github.com/"; do
  if ! git config --global --get-all url."https://github.com/".insteadOf \
    2>/dev/null | grep -qxF "$ssh_prefix"; then
    git config --global --add url."https://github.com/".insteadOf "$ssh_prefix"
  fi
done
if gh auth status >/dev/null 2>&1; then
  gh auth setup-git --hostname github.com --force
else
  echo "devbox: gh is not authenticated; run 'gh auth login' on the host or in the VM" >&2
fi

# Third-party packages, Rust, browser/model prefetch, and automatic version
# checks ran as devbox-toolbuilder with an empty environment and no host mounts.
for executable in \
  opencode coderabbit cr markdownlint-cli2 playwright-cli repomix \
  gws pre-commit pipenv yamllint \
  actionlint semble-bin rustup rustc cargo golangci-lint gocyclo
do
  [[ -x "$TOOL_BUILDER_HOME/.local/bin/$executable" \
    || -x "$TOOL_BUILDER_HOME/.cargo/bin/$executable" ]] \
    || { echo "devbox: isolated tool $executable is missing" >&2; exit 1; }
done
copy_if_changed "/var/lib/devbox-vm/tool-assets/semble" \
  "$HOME/.local/bin/semble" 0755
copy_if_changed "/var/lib/devbox-vm/tool-assets/devbox-go" \
  "$HOME/.local/bin/devbox-go" 0755
copy_if_changed "/var/lib/devbox-vm/tool-assets/check_toolchain.py" \
  "$HOME/.local/bin/devbox-toolchain-check" 0755
ln -sfn "$TOOL_BUILDER_HOME/.local/bin/semble-bin" \
  "$HOME/.local/bin/semble-bin"
ln -sfn "$TOOL_BUILDER_HOME/.local/bin/rustup" "$HOME/.cargo/bin/rustup"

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

AST_GREP_SKILL_INTEGRITY="$(manifest_agent_skill ast_grep integrity)" || {
  echo "devbox: missing ast-grep agent-skill integrity policy" >&2
  exit 1
}
AST_GREP_COMMIT="$(manifest_agent_skill ast_grep commit)"
if [[ ! "$AST_GREP_COMMIT" =~ ^[0-9a-f]{40}$ ]]; then
  echo "devbox: invalid ast-grep skill commit in tool manifest" >&2
  exit 1
fi
AST_GREP_SKILL_SHA256=""
case "$AST_GREP_SKILL_INTEGRITY" in
  sha256)
    AST_GREP_SKILL_SHA256="$(manifest_agent_skill ast_grep sha256)" || {
      echo "devbox: missing ast-grep skill SHA-256 digest" >&2
      exit 1
    }
    if [[ ! "$AST_GREP_SKILL_SHA256" =~ ^[0-9a-f]{64}$ ]]; then
      echo "devbox: invalid ast-grep skill SHA-256 digest in tool manifest" >&2
      exit 1
    fi
    ;;
  version-only)
    if jq -e '.tools.ast_grep.agent_skill | has("sha256")' "$MANIFEST" >/dev/null; then
      echo "devbox: version-only ast-grep skill must not declare a stale SHA-256 digest" >&2
      exit 1
    fi
    echo "devbox: ast_grep.agent_skill uses version-only integrity; SHA-256 verification is skipped" >&2
    ;;
  *)
    echo "devbox: unknown ast-grep agent-skill integrity policy '$AST_GREP_SKILL_INTEGRITY'" >&2
    exit 1
    ;;
esac
# Include the integrity policy and digest in the stamp so tightening a cached
# skill from version-only to SHA-256 forces a fresh download and verification.
AST_GREP_SKILL_STATE_VALUE="${AST_GREP_COMMIT}|${AST_GREP_SKILL_INTEGRITY}|${AST_GREP_SKILL_SHA256:-}"
ast_grep_skill_state="$HOME/.local/share/devbox-toolchain/ast-grep-skill.commit"
if [[ ! -f "$ast_grep_skill_state" ]] \
  || [[ "$(cat "$ast_grep_skill_state")" != "$AST_GREP_SKILL_STATE_VALUE" ]] \
  || [[ ! -f "$HOME/.agents/skills/ast-grep/SKILL.md" ]] \
  || [[ ! -f "$HOME/.agents/skills/ast-grep-outline/SKILL.md" ]]; then
  tmp="$(mktemp -d "$HOME/.cache/ast-grep-skill.XXXXXX")"
  archive="$tmp/agent-skill-${AST_GREP_COMMIT}.tar.gz"
  curl --retry 3 --retry-connrefused -fsSL \
    "https://github.com/ast-grep/agent-skill/archive/${AST_GREP_COMMIT}.tar.gz" \
    -o "$archive"
  if [[ "$AST_GREP_SKILL_INTEGRITY" == sha256 ]]; then
    printf '%s  %s\n' "$AST_GREP_SKILL_SHA256" "$archive" | sha256sum -c -
  fi
  tar -C "$tmp" -xzf "$archive"
  skill_root="$tmp/agent-skill-${AST_GREP_COMMIT}/ast-grep/skills"
  rm -rf -- "$HOME/.agents/skills/ast-grep" \
    "$HOME/.agents/skills/ast-grep-outline"
  cp -R "$skill_root/ast-grep" "$HOME/.agents/skills/ast-grep"
  cp -R "$skill_root/outline" "$HOME/.agents/skills/ast-grep-outline"
  printf '%s\n' "$AST_GREP_SKILL_STATE_VALUE" >"$ast_grep_skill_state"
  rm -rf -- "$tmp"
fi

# Krew is a kubectl plugin, so install it into the guest user's plugin store.
# verify_download checks the architecture-specific release archive before the
# archive's bootstrap binary is executed.
KREW_ARCH="$(manifest_arch)"
KREW_VERSION="$(manifest_version krew)"
KREW_ARTIFACT_VERSION="$(manifest_artifact_version krew "$KREW_ARCH")"
KREW_FINGERPRINT="$(manifest_integrity_fingerprint krew "$KREW_ARCH")"
krew_installed_version="$(kubectl krew version 2>/dev/null \
  | sed -nE 's/^GitTag[[:space:]]*:?[[:space:]]*v?([0-9]+\.[0-9]+\.[0-9]+).*$/\1/p' \
  | head -n1 || true)"
krew_fingerprint_file="$HOME/.local/share/devbox-toolchain/krew.integrity"
krew_recorded_fingerprint="$(cat "$krew_fingerprint_file" 2>/dev/null || true)"
if [[ "$krew_installed_version" != "$KREW_VERSION" \
  || "$krew_recorded_fingerprint" != "$KREW_FINGERPRINT" \
  || ! -x "$KREW_ROOT/bin/kubectl-krew" ]]; then
  (
    tmp="$(mktemp -d "$HOME/.cache/krew.XXXXXX")"
    trap 'rm -rf -- "$tmp"' EXIT
    archive="krew-linux_${KREW_ARCH}.tar.gz"
    curl --retry 3 --retry-connrefused -fsSL \
      "https://github.com/kubernetes-sigs/krew/releases/download/${KREW_ARTIFACT_VERSION}/${archive}" \
      -o "$tmp/$archive"
    verify_download krew "$KREW_ARCH" "$tmp/$archive"
    tar -C "$tmp" -xzf "$tmp/$archive" "./krew-linux_${KREW_ARCH}"
    bootstrap="$tmp/krew-linux_${KREW_ARCH}"
    if [[ ! -x "$bootstrap" ]]; then
      echo "devbox: downloaded Krew archive has no executable bootstrap" >&2
      exit 1
    fi
    "$bootstrap" install krew
    install -D -m 0755 "$bootstrap" "$KREW_ROOT/bin/kubectl-krew"
  )
  krew_installed_version="$(kubectl krew version 2>/dev/null \
    | sed -nE 's/^GitTag[[:space:]]*:?[[:space:]]*v?([0-9]+\.[0-9]+\.[0-9]+).*$/\1/p' \
    | head -n1 || true)"
  if [[ "$krew_installed_version" != "$KREW_VERSION" ]]; then
    echo "devbox: installed Krew version '${krew_installed_version:-unknown}', expected $KREW_VERSION" >&2
    exit 1
  fi
  krew_fingerprint_tmp="$(mktemp "$krew_fingerprint_file.XXXXXX")"
  printf '%s\n' "$KREW_FINGERPRINT" >"$krew_fingerprint_tmp"
  mv -f "$krew_fingerprint_tmp" "$krew_fingerprint_file"
fi

# Expose host agent configuration and non-conflicting skills through the
# guest-local overlay. The VM-owned skill names above take precedence.
host_agents="$HOME/.host-config/agents"
if [[ -n "$host_agents" && -d "$host_agents" ]]; then
  for source in "$host_agents"/*; do
    [[ -e "$source" || -L "$source" ]] || continue
    name="${source##*/}"
    [[ "$name" == skills ]] && continue
    destination="$HOME/.agents/$name"
    if [[ ! -e "$destination" && ! -L "$destination" ]]; then
      ln -s "$source" "$destination"
    fi
  done
  if [[ -d "$host_agents/skills" ]]; then
    for source in "$host_agents/skills"/*; do
      [[ -e "$source" || -L "$source" ]] || continue
      name="${source##*/}"
      destination="$HOME/.agents/skills/$name"
      if [[ ! -e "$destination" && ! -L "$destination" ]]; then
        ln -s "$source" "$destination"
      fi
    done
  fi
fi

# Rootless Podman's API socket is managed by the guest user's systemd manager.
XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export XDG_RUNTIME_DIR
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
user_manager_ready=false
for _ in {1..30}; do
  if systemctl --user show-environment >/dev/null 2>&1; then
    user_manager_ready=true
    break
  fi
  sleep 1
done
if [[ "$user_manager_ready" != true ]]; then
  echo "devbox: systemd user manager is unavailable for rootless Podman" >&2
  exit 1
fi

# Docker CE is provisioned as a rootful system service by the system script.
# Keep the user manager solely for rootless Podman's independent API socket.
systemctl --user enable --now podman.socket

# OpenCode is not started here; its first credential-aware shell owns the service.
if [[ "$previous_fingerprint" != "$fingerprint" ]]; then
  fingerprint_tmp="$(mktemp "$HOME/.local/share/devbox-toolchain/provisioning.fingerprint.XXXXXX")"
  printf '%s\n' "$fingerprint" >"$fingerprint_tmp"
  mv -f "$fingerprint_tmp" "$fingerprint_file"
fi
