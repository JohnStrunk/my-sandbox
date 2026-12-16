#!/bin/bash
# Install manifest-pinned language/package tools as the credential-isolated
# builder account. The guest user's host mounts are intentionally inaccessible.
set -euo pipefail

TOOL_HOME=/var/lib/devbox-toolbuilder
MANIFEST="${1:?usage: provision-tools.sh MANIFEST GUEST_HOME GUEST_UID TOOL_ASSETS}"
GUEST_HOME="${2:?usage: provision-tools.sh MANIFEST GUEST_HOME GUEST_UID TOOL_ASSETS}"
GUEST_UID="${3:?usage: provision-tools.sh MANIFEST GUEST_HOME GUEST_UID TOOL_ASSETS}"
TOOL_ASSETS="${4:?usage: provision-tools.sh MANIFEST GUEST_HOME GUEST_UID TOOL_ASSETS SRC_ROOT}"
SRC_ROOT="${5:?usage: provision-tools.sh MANIFEST GUEST_HOME GUEST_UID TOOL_ASSETS SRC_ROOT}"

if [[ "$(id -un)" != devbox-toolbuilder || "$HOME" != "$TOOL_HOME" ]]; then
  echo "devbox: package provisioning must run as devbox-toolbuilder" >&2
  exit 1
fi
if [[ ! "$GUEST_UID" =~ ^[0-9]+$ ]]; then
  echo "devbox: guest UID must be numeric" >&2
  exit 1
fi
if [[ -x "$GUEST_HOME/.host-config" ]]; then
  echo "devbox: toolbuilder can traverse the protected host-config mount parent" >&2
  exit 1
fi
if [[ -x "$SRC_ROOT" ]]; then
  echo "devbox: toolbuilder can traverse the protected source mount" >&2
  exit 1
fi
if [[ ! -r "$MANIFEST" || ! -r "$TOOL_ASSETS/devbox-go" \
  || ! -r "$TOOL_ASSETS/check_toolchain.py" || ! -r "$TOOL_ASSETS/semble" ]]; then
  echo "devbox: manifest or root-owned tool assets are unavailable" >&2
  exit 1
fi

export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/usr/local/node/bin:/usr/local/go/bin:/usr/local/bin:/usr/bin:/bin"
export UV_CACHE_DIR="$HOME/.cache/uv"
export CARGO_HOME="$HOME/.cargo"
export RUSTUP_HOME="$HOME/.rustup"
export PLAYWRIGHT_BROWSERS_PATH="$HOME/.cache/ms-playwright"
export HF_HOME="$HOME/.cache/semble/huggingface"
mkdir -p "$HOME/.cache/uv" "$HOME/.cache/semble" "$CARGO_HOME" "$RUSTUP_HOME" \
  "$PLAYWRIGHT_BROWSERS_PATH" "$HF_HOME" "$HOME/.local/bin"

declare -A VERSION_ONLY_DIAGNOSTICS=()

manifest_integrity_policy() {
  local tool="$1" policy
  if ! policy="$(jq -er --arg tool "$tool" '.tools[$tool].integrity' "$MANIFEST")"; then
    echo "devbox: missing integrity policy for manifest tool '$tool'" >&2
    return 1
  fi
  case "$policy" in
    sha256|version-only) ;;
    *)
      echo "devbox: unknown integrity policy '$policy' for manifest tool '$tool'" >&2
      return 1
      ;;
  esac
  printf '%s\n' "$policy"
}

report_version_only() {
  local artifact="$1"
  if [[ -z "${VERSION_ONLY_DIAGNOSTICS[$artifact]:-}" ]]; then
    echo "devbox: $artifact uses version-only integrity; manifest-level SHA-256 verification is skipped" >&2
    VERSION_ONLY_DIAGNOSTICS["$artifact"]=1
  fi
}

manifest_version() {
  local tool="$1" version policy
  policy="$(manifest_integrity_policy "$tool")" || return 1
  if [[ "$policy" == version-only ]]; then
    report_version_only "$tool"
  fi
  version="$(jq -er --arg tool "$tool" '.tools[$tool].version' "$MANIFEST")"
  version="${version#v}"
  if [[ ! "$version" =~ ^[0-9]+(\.[0-9]+){1,3}([+-][A-Za-z0-9.]+)?$ ]]; then
    echo "devbox: invalid version for manifest tool '$tool'" >&2
    return 1
  fi
  printf '%s\n' "$version"
}

manifest_checksum() {
  local tool="$1" arch="$2" checksum policy
  policy="$(manifest_integrity_policy "$tool")" || return 1
  if [[ "$policy" != sha256 ]]; then
    echo "devbox: refusing checksum lookup for version-only tool '$tool'" >&2
    return 1
  fi
  checksum="$(jq -er --arg tool "$tool" --arg arch "$arch" \
    '.tools[$tool].artifacts[$arch].sha256' "$MANIFEST")"
  if [[ ! "$checksum" =~ ^[0-9a-f]{64}$ ]]; then
    echo "devbox: invalid SHA-256 digest for manifest tool '$tool' ($arch)" >&2
    return 1
  fi
  printf '%s\n' "$checksum"
}

manifest_artifact_version() {
  local tool="$1" arch="$2" policy version artifact_version
  policy="$(manifest_integrity_policy "$tool")" || return 1
  if [[ "$policy" != sha256 ]]; then
    echo "devbox: refusing artifact tag lookup for version-only tool '$tool'" >&2
    return 1
  fi
  version="$(manifest_version "$tool")" || return 1
  artifact_version="$(jq -er --arg tool "$tool" --arg arch "$arch" \
    '.tools[$tool].artifacts[$arch].version' "$MANIFEST")" || {
    echo "devbox: missing $arch release tag for manifest tool '$tool'" >&2
    return 1
  }
  if [[ ! "$artifact_version" =~ ^v?[0-9]+(\.[0-9]+){1,3}([+-][A-Za-z0-9.]+)?$ ]] \
    || [[ "${artifact_version#v}" != "$version" ]]; then
    echo "devbox: invalid or unsynchronized $arch release tag for manifest tool '$tool'" >&2
    return 1
  fi
  printf '%s\n' "$artifact_version"
}

verify_download() {
  local tool="$1" arch="$2" path="$3" checksum policy
  policy="$(manifest_integrity_policy "$tool")" || return 1
  if [[ "$policy" == version-only ]]; then
    report_version_only "$tool"
    return 0
  fi
  checksum="$(manifest_checksum "$tool" "$arch")"
  printf '%s  %s\n' "$checksum" "$path" | sha256sum -c -
}

manifest_integrity_fingerprint() {
  local tool="$1" arch="$2" policy version artifact_version checksum
  policy="$(manifest_integrity_policy "$tool")" || return 1
  version="$(manifest_version "$tool")" || return 1
  if [[ "$policy" == version-only ]]; then
    printf '%s|version-only\n' "$version"
    return 0
  fi
  artifact_version="$(manifest_artifact_version "$tool" "$arch")" || return 1
  checksum="$(manifest_checksum "$tool" "$arch")" || return 1
  printf '%s|sha256|%s|%s\n' "$version" "$artifact_version" "$checksum"
}

ensure_npm_package() {
  local tool="$1" package="$2" version installed
  version="$(manifest_version "$tool")"
  installed="$(npm ls --global --prefix "$HOME/.local" --depth=0 --json 2>/dev/null \
    | jq -r --arg package "$package" '.dependencies[$package].version // ""' || true)"
  if [[ "$installed" != "$version" ]]; then
    npm install --global --prefix "$HOME/.local" --no-fund \
      "${package}@${version}"
  fi
}

ensure_uv_tool() {
  local tool="$1" package_spec="$2" command="$3" expected installed=""
  expected="$(manifest_version "$tool")"
  if [[ -x "$HOME/.local/bin/$command" ]]; then
    installed="$("$HOME/.local/bin/$command" --version 2>/dev/null \
      | grep -Eo '[0-9]+\.[0-9]+\.[0-9]+([.-][[:alnum:].-]+)?' \
      | head -n1 || true)"
  fi
  if [[ "$installed" != "$expected" ]]; then
    uv tool install --force "$package_spec"
  fi
}

ensure_coderabbit_cli() {
  local expected installed=""
  expected="$(manifest_version coderabbit_cli)"
  if [[ -x "$HOME/.local/bin/coderabbit" ]]; then
    installed="$("$HOME/.local/bin/coderabbit" --version 2>&1 \
      | grep -Eo '[0-9]+\.[0-9]+\.[0-9]+([+-][[:alnum:].]+)?' \
      | head -n1 || true)"
  fi
  if [[ "$installed" != "$expected" ]]; then
    # The official Linux installer verifies CodeRabbit's signed release
    # manifest. Pin the exact version and keep installer state in the isolated
    # builder home; never expose the guest's ~/.coderabbit mount here.
    curl --retry 3 --retry-connrefused -fsSL \
      https://cli.coderabbit.ai/install.sh \
      | env CODERABBIT_VERSION="$expected" \
        CODERABBIT_INSTALL_DIR="$HOME/.local/bin" \
        CR_CLI_SKIP_LOGIN=1 \
        sh
  fi
}

# mermaid-cli's puppeteer dependency must not download a duplicate Chromium
# at install time: the mmdc wrapper installed below points puppeteer at the
# shared chrome-for-testing binary that Playwright provisioning manages.
export PUPPETEER_SKIP_DOWNLOAD=1

ensure_npm_package opencode @opencode/cli
ensure_npm_package markdownlint_cli2 markdownlint-cli2
ensure_npm_package playwright_cli @playwright/cli
ensure_npm_package repomix repomix
ensure_npm_package google_workspace_cli @googleworkspace/cli
ensure_npm_package mermaid_cli @mermaid-js/mermaid-cli
ensure_coderabbit_cli

# npm recreates its `mmdc` bin link on every install. Keep the real binary as
# `mmdc-bin` (the `semble`/`semble-bin` pattern) and install a wrapper that
# points puppeteer at the shared chrome-for-testing binary, so plain `mmdc`
# works for the guest user without environment plumbing.
if [[ -L "$HOME/.local/bin/mmdc" ]]; then
  mv -f "$HOME/.local/bin/mmdc" "$HOME/.local/bin/mmdc-bin"
fi
if [[ ! -x "$HOME/.local/bin/mmdc-bin" ]]; then
  # Repair a missing real binary (for example after manual deletion) by
  # reinstalling and retrying the rename. Remove a non-symlink `mmdc` first:
  # npm's bin linking must not collide with the wrapper file, and how npm
  # treats an existing regular file is not a stable contract.
  [[ -L "$HOME/.local/bin/mmdc" ]] || rm -f "$HOME/.local/bin/mmdc"
  npm install --global --prefix "$HOME/.local" --no-fund \
    "@mermaid-js/mermaid-cli@$(manifest_version mermaid_cli)"
  if [[ -L "$HOME/.local/bin/mmdc" ]]; then
    mv -f "$HOME/.local/bin/mmdc" "$HOME/.local/bin/mmdc-bin"
  fi
fi
cat >"$HOME/.local/bin/mmdc.wrapper-new" <<'WRAPPER'
#!/bin/bash
# mmdc wrapper: run the manifest-pinned mermaid-cli with the shared
# chrome-for-testing binary that Playwright provisioning installs.
set -euo pipefail
mmdc_bin="${MMDC_BIN:-/var/lib/devbox-toolbuilder/.local/bin/mmdc-bin}"
if [[ -n "${PUPPETEER_EXECUTABLE_PATH:-}" ]]; then
  # A caller-supplied browser path wins; do not override it.
  exec "$mmdc_bin" "$@"
fi
playwright_cache=/var/lib/devbox-toolbuilder/.cache/ms-playwright
chrome=""
while IFS= read -r candidate; do
  [[ -x "$candidate" ]] && chrome="$candidate"
done < <(printf '%s\n' "$playwright_cache"/chromium-*/chrome-linux*/chrome | sort -V)
if [[ -z "$chrome" ]]; then
  echo "mmdc: no shared chrome-for-testing binary under $playwright_cache" >&2
  exit 1
fi
export PUPPETEER_EXECUTABLE_PATH="$chrome"
exec "$mmdc_bin" "$@"
WRAPPER
chmod 0755 "$HOME/.local/bin/mmdc.wrapper-new"
mv -f "$HOME/.local/bin/mmdc.wrapper-new" "$HOME/.local/bin/mmdc"

ensure_uv_tool pre_commit "pre-commit==$(manifest_version pre_commit)" pre-commit
ensure_uv_tool pipenv "pipenv==$(manifest_version pipenv)" pipenv
ensure_uv_tool yamllint "yamllint==$(manifest_version yamllint)" yamllint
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
esac
rustup_fingerprint="$(manifest_integrity_fingerprint rustup "$checksum_arch")"
rustup_installed="$(rustup --version 2>/dev/null | awk '{print $2}' || true)"
rustup_stamp="$HOME/.cache/tool-integrity/rustup"
if [[ "$rustup_installed" != "$rustup_version" ]] \
  || [[ ! -f "$rustup_stamp" ]] \
  || [[ "$(cat "$rustup_stamp")" != "$rustup_fingerprint" ]]; then
  install -d -m 0700 "${rustup_stamp%/*}"
  tmp="$(mktemp -d "$HOME/.cache/rustup.XXXXXX")"
  curl --retry 3 --retry-connrefused -fsSL \
    "https://static.rust-lang.org/rustup/archive/${rustup_version}/${rustup_arch}/rustup-init" \
    -o "$tmp/rustup-init"
  verify_download rustup "$checksum_arch" "$tmp/rustup-init"
  chmod 0755 "$tmp/rustup-init"
  "$tmp/rustup-init" -y --no-modify-path --default-toolchain none
  rm -rf -- "$tmp"
  printf '%s\n' "$rustup_fingerprint" >"$rustup_stamp.new"
  mv -f "$rustup_stamp.new" "$rustup_stamp"
fi
# rustup 1.29.2 self-updated during fresh provisioning; persist this setting
# so it cannot drift from the manifest pin.
if ! "$HOME/.cargo/bin/rustup" set auto-self-update disable; then
  echo "devbox: failed to disable rustup auto-self-update" >&2
  exit 1
fi
if ! rustup toolchain list | grep -q "^${rust_version}-"; then
  rustup toolchain install "$rust_version" --profile minimal --no-self-update
fi
rustup default "$rust_version"

GOLANGCI_VERSION="$(manifest_version golangci_lint)"
GOLANGCI_ARTIFACT_VERSION="$(manifest_artifact_version golangci_lint "$checksum_arch")"
GOLANGCI_FINGERPRINT="$(manifest_integrity_fingerprint golangci_lint "$checksum_arch")"
golangci_installed="$("$HOME/.local/bin/golangci-lint" --version 2>/dev/null \
  | grep -Eo '[0-9]+\.[0-9]+\.[0-9]+' | head -n1 || true)"
golangci_stamp="$HOME/.cache/tool-integrity/golangci_lint"
if [[ "$golangci_installed" != "$GOLANGCI_VERSION" ]] \
  || [[ ! -f "$golangci_stamp" ]] \
  || [[ "$(cat "$golangci_stamp")" != "$GOLANGCI_FINGERPRINT" ]]; then
  archive="golangci-lint-${GOLANGCI_VERSION}-linux-${checksum_arch}.tar.gz"
  tmp="$(mktemp -d "$HOME/.cache/golangci-lint.XXXXXX")"
  curl --retry 3 --retry-connrefused -fsSL \
    "https://github.com/golangci/golangci-lint/releases/download/${GOLANGCI_ARTIFACT_VERSION}/${archive}" \
    -o "$tmp/$archive"
  verify_download golangci_lint "$checksum_arch" "$tmp/$archive"
  tar -xOzf "$tmp/$archive" \
    "golangci-lint-${GOLANGCI_VERSION}-linux-${checksum_arch}/golangci-lint" \
    >"$tmp/golangci-lint"
  test -s "$tmp/golangci-lint"
  install -m 0755 "$tmp/golangci-lint" "$HOME/.local/bin/golangci-lint"
  rm -rf -- "$tmp"
  install -d -m 0700 "${golangci_stamp%/*}"
  printf '%s\n' "$GOLANGCI_FINGERPRINT" >"$golangci_stamp.new"
  mv -f "$golangci_stamp.new" "$golangci_stamp"
fi

ACTIONLINT_VERSION="$(manifest_version actionlint)"
ACTIONLINT_ARTIFACT_VERSION="$(manifest_artifact_version actionlint "$checksum_arch")"
ACTIONLINT_FINGERPRINT="$(manifest_integrity_fingerprint actionlint "$checksum_arch")"
actionlint_installed="$("$HOME/.local/bin/actionlint" -version 2>/dev/null \
  | grep -Eo '[0-9]+\.[0-9]+\.[0-9]+' | head -n1 || true)"
actionlint_stamp="$HOME/.cache/tool-integrity/actionlint"
if [[ "$actionlint_installed" != "$ACTIONLINT_VERSION" ]] \
  || [[ ! -f "$actionlint_stamp" ]] \
  || [[ "$(cat "$actionlint_stamp")" != "$ACTIONLINT_FINGERPRINT" ]]; then
  archive="actionlint_${ACTIONLINT_VERSION}_linux_${checksum_arch}.tar.gz"
  tmp="$(mktemp -d "$HOME/.cache/actionlint.XXXXXX")"
  curl --retry 3 --retry-connrefused -fsSL \
    "https://github.com/rhysd/actionlint/releases/download/${ACTIONLINT_ARTIFACT_VERSION}/${archive}" \
    -o "$tmp/$archive"
  verify_download actionlint "$checksum_arch" "$tmp/$archive"
  tar -xOzf "$tmp/$archive" actionlint >"$tmp/actionlint"
  test -s "$tmp/actionlint"
  install -m 0755 "$tmp/actionlint" "$HOME/.local/bin/actionlint"
  rm -rf -- "$tmp"
  install -d -m 0700 "${actionlint_stamp%/*}"
  printf '%s\n' "$ACTIONLINT_FINGERPRINT" >"$actionlint_stamp.new"
  mv -f "$actionlint_stamp.new" "$actionlint_stamp"
fi

GOCYCLO_VERSION="$(manifest_version gocyclo)"
gocyclo_installed=""
if [[ -x "$HOME/.local/bin/gocyclo" ]]; then
  # Keep this accepted version grammar in sync with lima/check_toolchain.py.
  gocyclo_installed="$(go version -m "$HOME/.local/bin/gocyclo" 2>/dev/null \
    | sed -nE 's/^[[:space:]]*mod[[:space:]]+github\.com\/fzipp\/gocyclo[[:space:]]+v?([0-9]+\.[0-9]+\.[0-9]+([+-][A-Za-z0-9.]+)?)([[:space:]]|$).*/\1/p' \
    | head -n1 || true)"
fi
if [[ "$gocyclo_installed" != "$GOCYCLO_VERSION" ]]; then
  # Do not let module directives trigger an implicit toolchain download.
  GOTOOLCHAIN=local GOBIN="$HOME/.local/bin" go install \
    "github.com/fzipp/gocyclo/cmd/gocyclo@v${GOCYCLO_VERSION}"
fi

# The browser and model caches live on the VM disk under the builder home.
# ACLs grant the guest access only to these non-secret cache contents.
playwright-cli install-browser chrome-for-testing
fixture="$(mktemp -d "$HOME/.cache/semble/prefetch.XXXXXX")"
prefetch_index="$(mktemp -d "$HOME/.cache/semble/prefetch-index.XXXXXX")"
trap 'rm -rf -- "$fixture" "$prefetch_index"' EXIT
printf '%s\n' \
  'def retry_failed_request(request):' \
  '    for attempt in range(3):' \
  '        try:' \
  '            return request()' \
  '        except TimeoutError:' \
  '            continue' \
  >"$fixture/retry.py"
SEMBLE_CACHE_LOCATION="$prefetch_index" \
  "$HOME/.local/bin/semble-bin" search "retry failed requests" \
  "$fixture" --format json >/dev/null
rm -rf -- "$fixture" "$prefetch_index"
trap - EXIT

install -D -m 0755 "$TOOL_ASSETS/semble" "$HOME/.local/bin/semble"

# Krew is guest-user-owned and installed by provision-user.sh after this
# isolated builder runs. Check every other manifest-pinned tool here.
/usr/bin/python3 -I -S "$TOOL_ASSETS/check_toolchain.py" \
  --manifest "$MANIFEST" --skip-tool krew

# Runtime can execute the read-only browser and read/update only the model
# cache. This account remains unable to traverse the guest's host-config parent.
chmod -R a+rX "$PLAYWRIGHT_BROWSERS_PATH"
chmod -R a+rX "$HF_HOME"
find "$HF_HOME" -type d \
  -exec setfacl -m "u:${GUEST_UID}:rwx,d:u:${GUEST_UID}:rwx" {} +
find "$HF_HOME" -type f -exec setfacl -m "u:${GUEST_UID}:rw" {} +
