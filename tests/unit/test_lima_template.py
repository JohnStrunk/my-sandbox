"""Unit tests for the lima/devbox.yaml VM template and its scripts."""

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from lima.check_toolchain import canonical_search_path

LIMA_DIR = "lima"

# Section heading of the #287 session-data policy in lima/mount-policy.md;
# lima/README.md cites it by name.
SESSION_DATA_POLICY_HEADING = "Session-data sharing policy (#287)"

# Section heading of the #558 Miro MCP OAuth credential policy in
# lima/mount-policy.md; the mount decision matrix cites it by name.
MIRO_CREDENTIAL_HEADING = "Miro MCP OAuth credential (#558)"

# Public Docker Release key ID (fingerprint suffix), not a secret.
DOCKER_RPM_KEY_ID = "c52feb6b621e9f35"  # pragma: allowlist secret

EXPECTED_MOUNT_LOCATIONS = {
    "~/.agents",
    "~/.coderabbit",
    "~/.config/acli",
    "~/.config/gcloud",
    "~/.config/gh",
    "~/.config/gws",
    "~/.config/opencode",
    "~/.local/share/opencode",
    "~/.local/state/devbox-opencode",
    "~/.local/state/opencode",
    "~/kb",
    "~/src",
}

EXPECTED_READ_ONLY_MOUNTS = {"~/.agents", "~/.local/state/opencode"}

# Skills stay guest-local; the persistent state mount is linked at
# ~/.local/state/opencode rather than its host source name.
EXPECTED_SHARED_RELS = sorted(
    location.removeprefix("~/")
    for location in EXPECTED_MOUNT_LOCATIONS
    if location not in {"~/.agents", "~/.local/state/devbox-opencode"}
)

_SCRIPTS = (
    "provision-system.sh",
    "provision-user.sh",
    "provision-vm-level.sh",
    "probe-readiness.sh",
)


def _template(repo_root: Path) -> dict:
    return yaml.safe_load((repo_root / LIMA_DIR / "devbox.yaml").read_text())


def _script(repo_root: Path, name: str) -> str:
    return (repo_root / LIMA_DIR / name).read_text()


def _shell_function(text: str, name: str) -> str:
    """Return a top-level shell function definition from a script."""

    match = re.search(rf"(?ms)^{re.escape(name)}\(\) \{{\n.*?^\}}$", text)
    assert match, f"missing shell function {name!r}"
    return match.group(0)


def _version_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in value.split("."))


def _shared_rels_from_loop(text: str) -> list[str]:
    """Extract the entries of a `for rel in ...` loop body."""

    match = re.search(r"^for rel in \\\n(.*?)^\s*do$", text, re.DOTALL | re.MULTILINE)
    assert match, "no 'for rel in' loop found"
    entries = []
    for line in match.group(1).splitlines():
        entry = line.strip().rstrip("\\").strip()
        if entry:
            entries.append(entry)
    return entries


def _probe_required_tools(repo_root: Path) -> set[str]:
    probe = _script(repo_root, "probe-readiness.sh")
    required_tools = re.search(
        r"^for tool in \\\n(.*?)^do$",
        probe,
        re.DOTALL | re.MULTILINE,
    )
    assert required_tools, "no `for tool in` loop found in probe-readiness.sh"
    return set(required_tools.group(1).replace("\\", " ").split())


def _isolated_toolbuilder_executables(repo_root: Path) -> set[str]:
    """Parse the toolbuilder fail-fast command list from provision-user.sh."""

    user_script = _script(repo_root, "provision-user.sh")
    isolated_tools = re.search(
        r"^for executable in \\\n(.*?)^do$",
        user_script,
        re.DOTALL | re.MULTILINE,
    )
    assert isolated_tools, "isolated-tool fail-fast loop is missing"
    return set(isolated_tools.group(1).replace("\\", " ").split())


def _base_packages(repo_root: Path) -> str:
    """Return the shared Fedora package definitions."""
    packages = (repo_root / LIMA_DIR / "fedora-packages.sh").read_text()
    assert "DEVBOX_FEDORA_PACKAGES=(" in packages
    return packages


@pytest.mark.unit
def test_template_uses_qemu_with_nested_virtualization(repo_root: Path):
    config = _template(repo_root)

    assert config["vmType"] == "qemu"
    assert config["nestedVirtualization"] is True
    # The default cpuType ("host" on Linux/KVM) exposes VMX/SVM to the
    # guest; overriding it would break nested virtualization.
    assert "cpuType" not in config


@pytest.mark.unit
def test_template_minimum_lima_version(repo_root: Path):
    config = _template(repo_root)

    version = config["minimumLimaVersion"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    # 2.1.3 is the floor for the CVE-2026-53657 guest-agent fix.
    assert _version_tuple(version) >= (2, 1, 3)


@pytest.mark.unit
def test_template_resources(repo_root: Path):
    config = _template(repo_root)

    assert 6 <= config["cpus"] <= 8
    assert config["memory"] == "16GiB"
    assert config["disk"] == "100GiB"


@pytest.mark.unit
def test_template_images_are_digest_pinned_fedora(repo_root: Path):
    config = _template(repo_root)

    images = config["images"]
    assert {image["arch"] for image in images} == {"x86_64", "aarch64"}
    for image in images:
        assert image["location"].startswith("https://")
        assert "fedora" in image["location"].lower()
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", image["digest"])


@pytest.mark.unit
def test_template_mounts_are_the_expected_same_path_set(repo_root: Path):
    config = _template(repo_root)

    mounts = config["mounts"]
    locations = {mount["location"] for mount in mounts}
    assert locations == EXPECTED_MOUNT_LOCATIONS
    for mount in mounts:
        if mount["location"] == "~/src":
            assert mount["mountPoint"] == "{{.Param.SrcPath}}"
            assert mount["writable"] is True
        else:
            assert mount["mountPoint"].startswith("{{.Home}}/.host-config/")
            assert mount["writable"] is (
                mount["location"] not in EXPECTED_READ_ONLY_MOUNTS
            )
        # Never mount all of $HOME.
        assert mount["location"] != "~"
    # OpenCode's host state is only a read-only seed; the L1 service writes to
    # a separate persistent host directory.
    mounts_by_location = {mount["location"]: mount for mount in mounts}
    assert mounts_by_location["~/.local/state/opencode"]["writable"] is False
    assert mounts_by_location["~/.local/state/devbox-opencode"]["writable"] is True
    assert (
        mounts_by_location["~/.local/state/opencode"]["mountPoint"]
        == "{{.Home}}/.host-config/local/state/opencode-seed"
    )
    assert (
        mounts_by_location["~/.local/state/devbox-opencode"]["mountPoint"]
        == "{{.Home}}/.host-config/local/state/devbox-opencode"
    )
    assert mounts_by_location["~/.coderabbit"]["mountPoint"] == (
        "{{.Home}}/.host-config/coderabbit"
    )
    assert mounts_by_location["~/.coderabbit"]["writable"] is True


@pytest.mark.unit
def test_coderabbit_config_mount_policy_is_l1_only(repo_root: Path):
    policy = (repo_root / "lima" / "mount-policy.md").read_text()

    assert "`~/.coderabbit`" in policy
    assert "`~/.host-config/coderabbit`" in policy
    assert "Nested L2s receive no CodeRabbit config or host credentials." in policy


@pytest.mark.unit
def test_host_agent_skills_are_read_only_and_overlayed_in_guest(repo_root: Path):
    config = _template(repo_root)
    agents_mount = next(
        mount for mount in config["mounts"] if mount["location"] == "~/.agents"
    )
    user_script = _script(repo_root, "provision-user.sh")

    assert agents_mount["writable"] is False
    assert agents_mount["mountPoint"] == "{{.Home}}/.host-config/agents"
    assert 'if [[ -L "$HOME/.agents" ]]; then' in user_script
    assert 'host_agents="$HOME/.host-config/agents"' in user_script
    assert "devbox-tools" in user_script
    assert "for skill in devbox-tools miro; do" in user_script
    assert 'ln -s "$source" "$destination"' in user_script


@pytest.mark.unit
def test_third_party_package_installs_run_as_credential_isolated_builder(
    repo_root: Path,
):
    system_script = _script(repo_root, "provision-system.sh")
    user_script = _script(repo_root, "provision-user.sh")
    tool_script = _script(repo_root, "provision-tools.sh")

    assert "npm install --global" not in system_script
    assert "npm install --global" not in user_script
    assert 'npm install --global --prefix "$HOME/.local"' in tool_script
    assert "uv tool install --force" in tool_script
    assert 'as_toolbuilder /bin/bash "$tool_script_snapshot"' in system_script
    assert "ensure_coderabbit_cli" in tool_script
    assert 'CODERABBIT_VERSION="$expected"' in tool_script
    assert 'CODERABBIT_INSTALL_DIR="$HOME/.local/bin"' in tool_script
    assert "CR_CLI_SKIP_LOGIN=1" in tool_script
    assert "https://cli.coderabbit.ai/install.sh" in tool_script
    assert "env -i" in system_script
    assert 'setfacl --modify "u:$(id -u "$DEVBOX_USER"):--x"' in system_script
    assert 'runuser -u "$TOOL_BUILDER_USER"' in system_script
    assert 'protect_guest_mount_parent "$src_alias_parent" "SrcPath"' in system_script
    assert 'case "$src_alias_parent_real/" in' in system_script
    assert '"$DEVBOX_GUEST_HOME_REAL/"*' in system_script
    assert '[[ -x "$SRC_ROOT" ]]' in tool_script


@pytest.mark.unit
def test_readiness_uses_builder_check_stamp_not_guest_tool_execution(
    repo_root: Path,
):
    probe = _script(repo_root, "probe-readiness.sh")

    assert "manifest.sha256" in probe
    assert '"$HOME/.local/bin/devbox-toolchain-check"' not in probe
    assert 'PLAYWRIGHT_BROWSERS_PATH="$TOOL_BUILDER_HOME/.cache/ms-playwright"' in probe
    assert 'HF_HOME="$TOOL_BUILDER_HOME/.cache/semble/huggingface"' in probe


@pytest.mark.unit
def test_system_script_installs_the_system_wide_toolchain_check(repo_root: Path):
    system_script = _script(repo_root, "provision-system.sh")

    # /usr/local/bin is on the minimal PATH, so the wrapper (issue #494) stays
    # reachable without the login-shell toolchain profile.
    assert (
        "toolchain_check_wrapper=/usr/local/bin/devbox-toolchain-check" in system_script
    )
    assert (
        "exec /usr/bin/python3 -I -S /var/lib/devbox-vm/tool-assets/check_toolchain.py"
        in system_script
    )
    # The wrapper must read the root-owned snapshot, not the guest-writable
    # /etc/devbox symlink.
    assert '  --manifest /var/lib/devbox-vm/tool-versions.json "$@"' in system_script
    assert 'if ! cmp -s "$toolchain_check_tmp" "$toolchain_check_wrapper"; then' in (
        system_script
    )
    assert (
        'install -m 0755 "$toolchain_check_tmp" "$toolchain_check_wrapper"'
        in system_script
    )
    # A symlinked tool-assets directory must be refused before install -d,
    # the same way a symlinked /var/lib/devbox-vm is refused.
    refusal = re.search(
        r'if \[\[ -L "\$tool_assets_dir" \]\]; then\n'
        r"(.*?)\nfi\ninstall -d -m 0755 -o root -g root \"\$tool_assets_dir\"",
        system_script,
        re.DOTALL,
    )
    assert refusal, "the symlinked tool-assets refusal is missing"
    assert "devbox: refusing symlinked tool-assets directory" in refusal.group(1)
    assert "exit 1" in refusal.group(1)


@pytest.mark.unit
def test_probe_requires_the_system_toolchain_check_wrapper(repo_root: Path):
    probe = _script(repo_root, "probe-readiness.sh")
    inline_probe = _template(repo_root)["probes"][0]["script"]

    # command -v would also match the user-level copy in ~/.local/bin, so the
    # probe must prove the system-wide wrapper itself (issue #494).
    wrapper_check = (
        "test -x /usr/local/bin/devbox-toolchain-check \\\n"
        '  || fail "system toolchain check wrapper is not installed"'
    )
    assert wrapper_check in probe
    assert wrapper_check in inline_probe
    assert "devbox-toolchain-check" not in _probe_required_tools(repo_root)


@pytest.mark.unit
def test_canonical_search_path_matches_the_profile_toolchain_path(repo_root: Path):
    """The checker's search path must not drift from the profile PATH (#494)."""
    system_script = _script(repo_root, "provision-system.sh")
    profile_exports = re.findall(r'^export PATH="(.*)"$', system_script, re.MULTILINE)
    assert len(profile_exports) == 1, "expected one toolchain profile PATH export"
    # Compare only the entries that do not depend on variable expansion
    # ($HOME, $KREW_ROOT, $CARGO_HOME, $GOPATH, $PATH).
    profile_entries = profile_exports[0].split(":")
    literal_entries = [entry for entry in profile_entries if "$" not in entry]
    assert literal_entries, "the toolchain profile PATH has no literal entries"

    canonical_entries = canonical_search_path().split(os.pathsep)

    for entry in literal_entries:
        assert entry in canonical_entries, entry
    positions = [canonical_entries.index(entry) for entry in literal_entries]
    assert positions == sorted(positions), (
        "the canonical search path reordered the profile toolchain directories"
    )


@pytest.mark.unit
def test_go_linters_install_from_the_pinned_manifest(repo_root: Path):
    tool_script = _script(repo_root, "provision-tools.sh")

    assert 'GOLANGCI_VERSION="$(manifest_version golangci_lint)"' in tool_script
    assert (
        'GOLANGCI_ARTIFACT_VERSION="$(manifest_artifact_version golangci_lint '
        '"$checksum_arch")"' in tool_script
    )
    assert (
        'GOLANGCI_FINGERPRINT="$(manifest_integrity_fingerprint golangci_lint '
        '"$checksum_arch")"' in tool_script
    )
    assert 'verify_download golangci_lint "$checksum_arch" "$tmp/$archive"' in (
        tool_script
    )
    assert (
        "https://github.com/golangci/golangci-lint/releases/download/"
        "${GOLANGCI_ARTIFACT_VERSION}/${archive}"
    ) in tool_script
    assert (
        'install -m 0755 "$tmp/golangci-lint" '
        '"$HOME/.local/bin/golangci-lint"' in tool_script
    )

    assert 'GOCYCLO_VERSION="$(manifest_version gocyclo)"' in tool_script
    assert 'go version -m "$HOME/.local/bin/gocyclo"' in tool_script
    assert (
        'GOTOOLCHAIN=local GOBIN="$HOME/.local/bin" go install \\\n'
        '    "github.com/fzipp/gocyclo/cmd/gocyclo@v${GOCYCLO_VERSION}"' in tool_script
    )


@pytest.mark.parametrize("suffix", ["-rc.1", "+build.5"])
@pytest.mark.unit
def test_gocyclo_provisioning_parser_preserves_version_suffix(
    repo_root: Path, suffix: str
):
    tool_script = _script(repo_root, "provision-tools.sh")
    parser = re.search(r"sed -nE '([^']*gocyclo[^']*)'", tool_script)
    manifest = json.loads((repo_root / LIMA_DIR / "tool-versions.json").read_text())
    base_version = (
        manifest["tools"]["gocyclo"]["version"]
        .removeprefix("v")
        .split("-", 1)[0]
        .split("+", 1)[0]
    )
    version = base_version + suffix

    assert parser, "gocyclo module version parser is missing"
    build_info = f"gocyclo:\n\tmod\tgithub.com/fzipp/gocyclo\tv{version}\th1:sum\n"
    result = subprocess.run(
        ["sed", "-nE", parser.group(1)],
        input=build_info,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == version


@pytest.mark.parametrize("tool", ["golangci-lint", "gocyclo", "actionlint", "yamllint"])
@pytest.mark.unit
def test_user_script_checks_tools_in_isolated_toolbuilder_fail_fast_list(
    repo_root: Path, tool: str
):
    assert tool in _isolated_toolbuilder_executables(repo_root)


@pytest.mark.unit
def test_actionlint_installs_from_the_pinned_manifest(repo_root: Path):
    tool_script = _script(repo_root, "provision-tools.sh")

    assert 'ACTIONLINT_VERSION="$(manifest_version actionlint)"' in tool_script
    assert (
        'ACTIONLINT_ARTIFACT_VERSION="$(manifest_artifact_version actionlint '
        '"$checksum_arch")"' in tool_script
    )
    assert (
        'ACTIONLINT_FINGERPRINT="$(manifest_integrity_fingerprint actionlint '
        '"$checksum_arch")"' in tool_script
    )
    assert 'verify_download actionlint "$checksum_arch" "$tmp/$archive"' in (
        tool_script
    )
    assert (
        '"https://github.com/rhysd/actionlint/releases/download/'
        '${ACTIONLINT_ARTIFACT_VERSION}/${archive}"' in tool_script
    )
    assert 'tar -xOzf "$tmp/$archive" actionlint >"$tmp/actionlint"' in tool_script
    assert (
        'install -m 0755 "$tmp/actionlint" "$HOME/.local/bin/actionlint"' in tool_script
    )
    assert '"$actionlint_stamp"' in tool_script


@pytest.mark.unit
def test_yamllint_installs_from_the_pinned_manifest_with_uv(repo_root: Path):
    tool_script = _script(repo_root, "provision-tools.sh")

    assert (
        'ensure_uv_tool yamllint "yamllint==$(manifest_version yamllint)" '
        "yamllint" in tool_script
    )


@pytest.mark.unit
def test_envtest_asset_store_is_not_provisioned_required_or_documented(
    repo_root: Path,
):
    envtest_references = ("kubebuilder-envtest", "setup-envtest")
    provisioning_and_probe_files = (
        "lima/fedora-packages.sh",
        "lima/provision-vm-level.sh",
        "lima/provision-system.sh",
        "lima/provision-user.sh",
        "lima/provision-tools.sh",
        "lima/probe-readiness.sh",
        "lima/devbox.yaml",
    )

    for relative_path in provisioning_and_probe_files:
        source = (repo_root / relative_path).read_text()
        for reference in envtest_references:
            assert reference not in source, relative_path

    for relative_path in (
        "README.md",
        "lima/README.md",
        "lima/mount-policy.md",
        "lima/agent-skills/devbox-tools/SKILL.md",
        "lima/agent-skills/miro/SKILL.md",
    ):
        documentation = (repo_root / relative_path).read_text()
        for reference in envtest_references:
            assert reference not in documentation, relative_path


@pytest.mark.unit
def test_new_group_memberships_terminate_stale_lima_session(repo_root: Path):
    system_script = _script(repo_root, "provision-system.sh")
    probe = _script(repo_root, "probe-readiness.sh")

    group_snapshot = 'existing_groups="$(id -nG "$DEVBOX_USER")"'
    membership_check = 'if [[ " $existing_groups " != *" $required_group "* ]]; then'
    usermod = 'usermod --append --groups kvm,libvirt,docker "$DEVBOX_USER"'
    conditional_termination = 'if [[ "$groups_changed" == true ]]; then'
    terminate_session = 'loginctl terminate-user "$DEVBOX_USER"'
    assert (
        system_script.index(group_snapshot)
        < system_script.index(membership_check)
        < system_script.index(usermod)
    )
    assert (
        system_script.index(usermod)
        < system_script.index(conditional_termination)
        < system_script.index(terminate_session)
    )
    assert conditional_termination in system_script
    assert 'loginctl terminate-user "$DEVBOX_USER" || true' in system_script
    assert "groups_changed=false" in system_script
    assert "groups_changed=true" in system_script
    assert "for required_group in kvm libvirt docker; do" in system_script
    termination_block = re.search(
        r'if \[\[ "\$groups_changed" == true \]\]; then\n(?P<body>.*?)\nfi',
        system_script,
        re.DOTALL,
    )
    assert termination_block
    assert terminate_session in termination_block.group("body")

    # Readiness must continue checking effective session groups and actual
    # socket access, rather than trusting only the group database.
    assert "id -nG | tr ' ' '\\n' | grep -qx docker" in probe
    assert '[[ -r "$DOCKER_SOCKET" && -w "$DOCKER_SOCKET" ]]' in probe


@pytest.mark.unit
def test_readiness_checks_private_guest_task_scratch(repo_root: Path):
    probe = _script(repo_root, "probe-readiness.sh")

    assert "OPENCODE_TMP=/tmp/opencode" in probe
    assert "stat -c '%u:%g:%a' -- \"$OPENCODE_TMP\"" in probe
    assert '"$metadata" != "0:0:1777"' in probe
    assert 'mktemp -d "$OPENCODE_TMP/readiness.XXXXXXXX"' in probe
    assert "stat -c '%a' -- \"$task_dir\"" in probe
    assert 'printf \'%s\\n\' "$expected" >"$sentinel"' in probe
    assert 'read -r actual <"$sentinel"' in probe
    assert 'current_user="$(id -un)"' in probe
    assert "'$current_user'" in probe
    assert 'open("/proc/self/mountinfo", encoding="utf-8")' in probe
    assert "except UnicodeError:" in probe
    assert "raise SystemExit(2)" in probe


@pytest.mark.unit
def test_vm_skill_documents_private_ephemeral_task_scratch(repo_root: Path):
    skill = (repo_root / LIMA_DIR / "agent-skills/devbox-tools/SKILL.md").read_text()

    assert "Guest-local scratch path: `/tmp/opencode`" in skill
    assert 'task_dir="$(mktemp -d /tmp/opencode/task.XXXXXXXX)"' in skill
    assert 'chmod 0700 "$task_dir"' in skill
    assert "not host-mounted or persistent" in skill


@pytest.mark.unit
def test_vm_skill_description_triggers_on_availability_questions(repo_root: Path):
    """The skill must load for "is tool X installed?" questions (#494)."""
    skill = (repo_root / LIMA_DIR / "agent-skills/devbox-tools/SKILL.md").read_text()
    parts = skill.split("---\n", 2)
    assert len(parts) == 3, "the skill frontmatter is missing or unterminated"
    description = yaml.safe_load(parts[1])["description"]

    assert "whether a tool is installed or available" in description
    assert "which version it has" in description
    assert "before you report that a tool is missing" in description


@pytest.mark.unit
def test_vm_skill_documents_how_to_prove_availability(repo_root: Path):
    skill = (repo_root / LIMA_DIR / "agent-skills/devbox-tools/SKILL.md").read_text()
    heading = "## Proving availability"
    assert heading in skill, f"missing skill section {heading!r}"
    section = " ".join(skill.split(heading, 1)[1].split("\n## ", 1)[0].split())

    assert "Never claim a tool is unavailable without proof" in section
    assert "`devbox-toolchain-check --tool <tool>`" in section
    assert "`golangci_lint` or `golangci-lint`" in section
    assert "If the checker rejects the name" in section
    assert "`command -v <tool>`" in section
    assert "`source /etc/profile.d/devbox-toolchain.sh`" in section
    assert "Login shells read it" in section
    assert (
        "`/usr/local/bin/devbox-toolchain-check` is the system-wide entry point"
        in section
    )
    assert "`/var/lib/devbox-toolbuilder/.local/bin`" in section
    assert "the user-level `~/.local/bin/devbox-toolchain-check` works after" in (
        section
    )


@pytest.mark.unit
def test_vm_skill_documents_ruby_runtime_verification(repo_root: Path):
    skill = (repo_root / LIMA_DIR / "agent-skills/devbox-tools/SKILL.md").read_text()
    ruby_guidance = " ".join(
        skill.split("### Ruby", 1)[1].split("\n### ", 1)[0].split()
    )

    assert "Fedora's version-qualified RPM for the manifest pin" in ruby_guidance
    assert "currently Ruby 4.0.10 on Fedora 44" in ruby_guidance
    assert "`fedora-repos-archive`" in ruby_guidance
    assert (
        "`updates-archive` remains enabled VM-wide with repo cost `10000` "
        "and `skip_if_unavailable=True`" in ruby_guidance
    )
    assert "previously stable packages" in ruby_guidance
    assert (
        "DNF preflight checks whether the exact manifest pin can be resolved"
        in ruby_guidance
    )
    assert (
        "repo config sets `gpgcheck=1`; DNF RPM GPG signature verification "
        "remains enabled" in ruby_guidance
    )
    assert (
        "post-install check confirms `ruby --version` matches the manifest"
        in ruby_guidance
    )
    assert "Verify the pinned version with `devbox-toolchain-check`" in ruby_guidance


@pytest.mark.unit
def test_vm_skill_documents_go_linter_usage_and_compatibility(repo_root: Path):
    skill = (repo_root / LIMA_DIR / "agent-skills/devbox-tools/SKILL.md").read_text()
    go_linter_guidance = " ".join(
        skill.split("### Go source linters", 1)[1].split("\n### ", 1)[0].split()
    )
    readme = " ".join((repo_root / LIMA_DIR / "README.md").read_text().split())

    assert "`golangci-lint run ./...`" in go_linter_guidance
    assert "`gocyclo -top 10 .`" in go_linter_guidance
    assert "`gocyclo -over N .`" in go_linter_guidance
    assert "no version flag" in go_linter_guidance
    assert "go version -m" in go_linter_guidance
    assert "`golangci-lint --version`" in go_linter_guidance
    assert "`devbox-go` cannot change the linter's embedded compiler" in (
        go_linter_guidance
    )
    assert "VM's manifest-pinned Go compiler" in go_linter_guidance
    assert "`go vet ./...`" in go_linter_guidance
    assert "If `gocyclo` is unavailable" in go_linter_guidance
    assert "skip complexity analysis" in go_linter_guidance
    assert "unpinned binary" in go_linter_guidance
    assert "`devbox-toolchain-check`" in go_linter_guidance
    assert "`devbox --recreate`" in go_linter_guidance
    assert "existing VMs must use `devbox --recreate`" in readme


@pytest.mark.unit
def test_vm_skill_documents_c_cpp_toolchain(repo_root: Path):
    skill = (repo_root / LIMA_DIR / "agent-skills/devbox-tools/SKILL.md").read_text()
    heading = "### Fedora-provided C/C++ toolchain"
    assert heading in skill, f"missing skill section {heading!r}"
    section = " ".join(skill.split(heading, 1)[1].split("\n### ", 1)[0].split())

    for command in ("gcc", "g++", "make", "cmake", "gdb", "ninja", "pkg-config"):
        assert f"`{command}`" in section
    assert (
        "Use them for C/C++ projects that need native compilation, a build "
        "system, debugging, or system-library metadata." in section
    )
    assert "not manifest pins" in section
    assert "`gcc-c++` provides `g++`" in section
    assert "`ninja-build` provides `ninja`" in section
    assert "`pkgconf-pkg-config` provides `pkg-config`" in section
    assert "not installed by the Fedora container preflight" in section
    assert "cmake -S . -B build/devbox-ninja -G Ninja" in section
    assert "cmake --build build/devbox-ninja" in section
    assert "build only trusted project sources" in section
    assert (
        "Use `devbox-toolchain-check` to inspect the installed versions; it "
        "reports these Fedora tools without enforcing manifest pins." in section
    )
    assert (
        "If a command is missing or a project needs another compiler version, "
        "use its documented toolchain or CI rather than installing an unpinned "
        "compiler." in section
    )
    assert (
        "Existing VMs must use `devbox --recreate` to adopt package-set changes."
        in section
    )
    assert "recreation loses VM-local state" in section


@pytest.mark.unit
def test_vm_skill_documents_github_actions_and_yaml_checks(repo_root: Path):
    skill = (repo_root / LIMA_DIR / "agent-skills/devbox-tools/SKILL.md").read_text()
    section = " ".join(
        skill.split("### GitHub Actions and YAML checks", 1)[1]
        .split("\n### ", 1)[0]
        .split()
    )

    assert "actionlint" in section
    assert "yamllint" in section
    assert "Run `actionlint` from the repository root" in section
    assert "`yamllint --strict -c <project-config> <files>`" in section
    assert "with the project's config and explicit files" in section
    assert (
        "use the repository's configured CI or pre-commit check if present; "
        "otherwise report the check unavailable" in section
    )
    assert "Do not bootstrap an unpinned binary" in section
    assert "`devbox-toolchain-check` verifies both manifest pins" in section
    assert "`devbox --recreate`" in section
    assert "recreation loses VM-local state" in section


@pytest.mark.unit
def test_lima_readme_documents_github_actions_and_yaml_checks(repo_root: Path):
    readme_text = (repo_root / LIMA_DIR / "README.md").read_text()
    readme = " ".join(readme_text.split())
    section = " ".join(
        readme_text.split("### GitHub Actions and YAML checks", 1)[1]
        .split("\n## ", 1)[0]
        .split()
    )

    assert "actionlint" in section
    assert "yamllint" in section
    assert "manifest-pinned versions" in section
    assert "existing VMs must use `devbox --recreate`" in readme
    assert "to adopt the new readiness checks" in readme
    assert "recreation loses VM-local state" in readme
    assert "Run `actionlint` from the repository root" in section
    assert "`yamllint --strict -c <project-config> <files>`" in section
    assert "with the project's config and explicit files" in section
    assert (
        "use the repository's configured CI or pre-commit check if present; "
        "otherwise report it unavailable" in section
    )
    assert "Do not bootstrap an unpinned binary" in section
    assert "`devbox-toolchain-check` verifies both manifest-pinned versions" in section


@pytest.mark.unit
def test_vm_skill_documents_safe_docker_buildx_usage_and_recreation(
    repo_root: Path,
):
    skill = (repo_root / LIMA_DIR / "agent-skills/devbox-tools/SKILL.md").read_text()
    normalized_skill = " ".join(skill.split())
    readme = " ".join((repo_root / LIMA_DIR / "README.md").read_text().split())

    assert "docker --context default build" in skill
    assert "env -u DOCKER_HOST -u DOCKER_CONTEXT" in skill
    assert "docker buildx version" in skill
    assert "DOCKER_BUILDKIT=1" in skill
    assert "guest-root-equivalent" in skill
    assert "podman build" in skill
    assert "not a drop-in replacement for BuildKit-only features" in normalized_skill
    assert (
        "Only the default `docker` driver is covered by this profile"
        in normalized_skill
    )
    assert (
        "`--allow` entitlements are outside the supported profile" in normalized_skill
    )
    assert (
        "Docker package selection lives in the embedded provisioner, so use "
        "`devbox --recreate` to adopt the current policy." in normalized_skill
    )
    assert (
        "Existing VMs can keep using their installed versions, but must be "
        "recreated with `devbox --recreate` to adopt the current floating "
        "policy; a normal restart does not update a complete package set." in readme
    )
    # The docs no longer warn that boot-time validation fails before
    # recreation; current preflight/toolchain checks do not require exact RPM
    # versions, while the legacy rollback mode remains documented.
    assert "boot-time toolchain/readiness validation can fail" not in readme
    assert (
        "Docker RPM versions are not exact-version assertions in this check." in readme
    )
    assert (
        "these checks do not require exact Docker RPM versions; "
        "`devbox-toolchain-check` excludes Docker RPMs" in readme
    )


@pytest.mark.unit
def test_probe_checks_readonly_host_agent_mount(repo_root: Path):
    probe = _script(repo_root, "probe-readiness.sh")

    assert '"$HOME/.host-config/agents"' in probe
    assert "$HOME/.agents is not the guest-local skill overlay" in probe
    assert "difft fd" in probe


@pytest.mark.unit
def test_agent_skill_integrity_policy_is_checked_before_archive_path_use(
    repo_root: Path,
):
    user_script = _script(repo_root, "provision-user.sh")

    assert "manifest_agent_skill ast_grep integrity" in user_script
    assert '[[ ! "$AST_GREP_COMMIT" =~ ^[0-9a-f]{40}$ ]]' in user_script
    assert '[[ ! "$AST_GREP_SKILL_SHA256" =~ ^[0-9a-f]{64}$ ]]' in user_script
    assert "  version-only)" in user_script
    assert "SHA-256 verification is skipped" in user_script
    assert (
        'AST_GREP_SKILL_STATE_VALUE="${AST_GREP_COMMIT}|'
        '${AST_GREP_SKILL_INTEGRITY}|${AST_GREP_SKILL_SHA256:-}"'
    ) in user_script
    assert '"$AST_GREP_SKILL_STATE_VALUE"' in user_script


@pytest.mark.unit
def test_binary_integrity_changes_invalidate_installed_version_stamps(
    repo_root: Path,
):
    system_script = _script(repo_root, "provision-system.sh")
    tool_script = _script(repo_root, "provision-tools.sh")
    downloaded_tools = (
        "node",
        "uv",
        "hadolint",
        "go",
        "limactl",
        "antigravity_cli",
        "acli",
        "kind",
        "kubectl",
        "helm",
        "ast_grep",
    )

    assert "manifest_integrity_fingerprint()" in system_script
    assert "artifact_integrity_matches()" in system_script
    assert "record_artifact_integrity()" in system_script
    assert "manifest_artifact_version()" in tool_script
    assert '[[ ! -x "$node_source/bin/node" ]]' in system_script
    assert 'rm -rf -- "$node_dir"' in system_script
    for tool in downloaded_tools:
        assert f"artifact_integrity_matches {tool} " in system_script
        assert f"record_artifact_integrity {tool} " in system_script

    assert "rustup_fingerprint" in tool_script
    assert '"$rustup_stamp"' in tool_script


@pytest.mark.unit
def test_template_disables_containerd(repo_root: Path):
    config = _template(repo_root)

    assert config["containerd"] == {"system": False, "user": False}


@pytest.mark.unit
def test_full_template_keeps_9p_until_direct_virtiofs_validation(
    repo_root: Path,
):
    config = _template(repo_root)

    assert config["mountType"] == "9p"
    template = (repo_root / LIMA_DIR / "devbox.yaml").read_text()
    # The corrected record names the symlink constraint and the resolution
    # pattern (#486); it must not claim a blanket startup failure.
    assert '"virtiofsd could not start in this environment" record' in template
    assert "path component is a symlink" in template
    assert "BindMountSharedDir" in template
    assert "readlink -f" in template
    assert "mount-policy.md" in template
    assert "gid-mapping limit" in template


@pytest.mark.unit
def test_mount_policy_documents_virtiofs_symlink_and_gid_mapping_constraints(
    repo_root: Path,
):
    policy = (repo_root / "lima" / "mount-policy.md").read_text()

    # #486: the policy records the constraint, the resolution pattern, and
    # the repeatable nested-L1 check.
    assert "## Virtiofs mount locations must not be symlinks" in policy
    assert "BindMountSharedDir" in policy
    assert "readlink -f" in policy
    assert "test_virtiofs_shared_dir_requires_a_resolved_location" in policy
    # #317: the policy records the guest gid mapping blocker, the repeatable
    # nested-L1 check, and the tested workarounds.
    assert "\n## Guest gid must match the host gid (#317)\n" in policy
    assert "gid_map" in policy
    assert "test_virtiofs_guest_gid_must_match_host_gid" in policy
    assert "translate-gid" in policy


@pytest.mark.unit
def test_mount_policy_decides_shared_session_data_policy(repo_root: Path):
    policy = (repo_root / "lima" / "mount-policy.md").read_text()
    heading = f"## {SESSION_DATA_POLICY_HEADING}"
    assert heading in policy, f"missing policy section {heading!r}"
    section = " ".join(policy.split(heading, 1)[1].split("\n## ", 1)[0].split())

    # The decision keeps the shared writable mount with a single writer.
    assert "`~/.local/share/opencode`" in section
    assert "`~/.host-config/local/share/opencode`" in section
    assert "writable host-to-L1 mount" in section
    # The single-writer rule is unconditional and names the only host write.
    assert (
        "Only one OpenCode writer exists: the L1 `devbox opencode` service" in section
    )
    assert "read-only at all times" in section
    assert "Do not run a host-side OpenCode writer" in section
    assert "Do not start a second OpenCode service" in section
    assert "remove old log files manually" in section
    assert "only host-side write" in section
    # The evidence and its limits stay recorded.
    assert "`BEGIN IMMEDIATE`" in section
    assert "gid-mapping" in section
    assert "PR #512" in section
    assert "no virtiofs SQLite result" in section
    assert "No test proves these" in section
    # The risk runs in both directions, even with no host process.
    assert "even when no host process runs" in section
    assert "corrupt or lose session data" in section
    # Readiness covers presence, symlink shape, and the parent ACL only.
    assert "guest-only parent ACL" in section
    assert (
        "does not validate the host source path, writability, or concurrency" in section
    )
    # The revisit condition names the upstream fix, the probe, and #486.
    assert "gid mapping or passes the virtiofsd" in section
    assert "(#317)" in section
    assert "non-symlink path (#486)" in section
    # The old open/blocked record is gone.
    assert "remains open/blocked" not in policy


@pytest.mark.unit
def test_mount_policy_documents_miro_credential_boundary(repo_root: Path):
    policy = (repo_root / "lima" / "mount-policy.md").read_text()
    heading = f"## {MIRO_CREDENTIAL_HEADING}"
    assert heading in policy, f"missing policy section {heading!r}"
    section = " ".join(policy.split(heading, 1)[1].split("\n## ", 1)[0].split())

    # The credential lives in the shared session database.
    assert "`~/.local/share/opencode/opencode.db`" in section
    assert "table `credential`" in section
    assert "label `miro`" in section
    # The directory is host-visible through the shared mount.
    assert "`~/.host-config/local/share/opencode`" in section
    assert "writable, 9p, host-to-L1 mount" in section
    assert "host-readable" in section
    # The grant scope and data classification stay recorded.
    assert "`canvas_update_from_svg`" in section
    assert "delete widgets" in section
    assert "RH-Restricted (+PII)" in section
    # The deletion steps name logout, revocation, and backup copies.
    assert "`opencode mcp logout miro`" in section
    assert "revoke" in section
    # Board history is the recovery path, with its limits.
    assert "`Board history`" in section
    assert "Activity" in section
    assert "Versions" in section
    assert "1000 deleted objects" in section
    assert "30 minutes" in section
    # The rejected alternatives stay recorded.
    assert "`XDG_DATA_HOME`" in section
    assert "`OPENCODE_DB`" in section
    assert "`mcp-auth.json`" in section
    # Nested VMs never receive the credential.
    assert "an L2 never receives" in section
    assert "`miro-credential-status.sh --require-absent`" in section
    # The host copy outlives VM recreation.
    assert "survives `devbox --stop` and `devbox --recreate`" in section
    # The mount decision matrix row for the directory cites this section.
    matrix_rows = [
        line
        for line in policy.splitlines()
        if line.startswith("| `~/.local/share/opencode` |")
    ]
    assert len(matrix_rows) == 1, f"expected one matrix row, got {matrix_rows!r}"
    assert f'"{MIRO_CREDENTIAL_HEADING}"' in matrix_rows[0]


@pytest.mark.unit
def test_lima_readme_and_template_state_the_session_data_single_writer_rule(
    repo_root: Path,
):
    readme = " ".join((repo_root / LIMA_DIR / "README.md").read_text().split())
    template = " ".join((repo_root / LIMA_DIR / "devbox.yaml").read_text().split())

    # The README names the rule, its conventional nature, and the policy
    # section; the old open/blocked record is gone.
    assert "the L1 `devbox opencode` service is the single writer" in readme
    assert "the host must not write" in readme
    assert "not enforced by the mount" in readme
    assert "read-only at all times" in readme
    assert f'"{SESSION_DATA_POLICY_HEADING}"' in readme
    assert "`mount-policy.md`" in readme
    assert "remains open/blocked" not in readme
    # The template states the unconditional rule at the mount it governs.
    assert "#287 single-writer rule" in template
    assert "the L1 devbox opencode service is the only writer" in template
    assert "the host is read-only at all times" in template
    assert "read-only session history" in template
    assert "session resume" not in template
    assert "lima/mount-policy.md" in template


@pytest.mark.unit
def test_lima_readme_names_virtiofs_symlink_and_gid_mapping_root_causes(
    repo_root: Path,
):
    readme = (repo_root / LIMA_DIR / "README.md").read_text()

    assert '"virtiofsd could not start" startup failure' in readme
    assert "component is a symlink" in readme
    assert "readlink -f" in readme
    assert "gid-mapping limit" in readme
    assert "decision is to keep 9p" in readme


@pytest.mark.unit
def test_lima_readme_records_virtiofs_blocked_by_gid_mapping(repo_root: Path):
    readme = (repo_root / LIMA_DIR / "README.md").read_text()

    assert "virtiofs after host validation" not in readme
    assert "9p, RW (virtiofs blocked: #317 gid mapping)" in readme


@pytest.mark.unit
def test_readiness_message_uses_runtime_config_launcher(repo_root: Path):
    message = _template(repo_root)["message"]

    assert "devbox opencode" in message
    assert "Avoid bare opencode" in message


@pytest.mark.unit
def test_provision_and_probe_scripts_are_referenced_and_valid(
    repo_root: Path,
):
    config = _template(repo_root)

    assert [(entry["mode"], entry["file"]) for entry in config["provision"]] == [
        ("system", "provision-vm-level.sh"),
        ("system", "provision-system.sh"),
        ("user", "provision-user.sh"),
    ]
    probes = config["probes"]
    assert len(probes) == 1
    assert probes[0]["mode"] == "readiness"
    assert "file" not in probes[0]
    # Lima embeds the probe script, so keep the inline copy in sync.
    assert probes[0]["script"] == _script(repo_root, "probe-readiness.sh")

    for name in _SCRIPTS:
        path = repo_root / LIMA_DIR / name
        assert path.is_file(), name
        # Lima requires provision and probe scripts to start with '#!'.
        assert path.read_text().startswith("#!"), name


@pytest.mark.unit
def test_params_are_consumed_by_the_user_script(repo_root: Path):
    config = _template(repo_root)

    assert config["param"] == {
        "GitUserName": "",
        "GitUserEmail": "",
        "SrcPath": "",
        "RepoPath": "",
        "KbPath": "",
        "VmLevel": "",
    }
    user_script = _script(repo_root, "provision-user.sh")
    # Lima rejects params that no script references ($PARAM_<Key>).
    assert "PARAM_GitUserName" in user_script
    assert "PARAM_GitUserEmail" in user_script
    assert "PARAM_RepoPath" in user_script
    assert "PARAM_RepoPath" in _script(repo_root, "provision-system.sh")
    assert "PARAM_SrcPath" in _script(repo_root, "provision-system.sh")
    assert "PARAM_KbPath" in _script(repo_root, "provision-system.sh")
    assert "PARAM_VmLevel" in _script(repo_root, "provision-system.sh")


@pytest.mark.unit
def test_scripts_contain_no_unexpected_go_template_expressions(
    repo_root: Path,
):
    # Only the system script uses the single user variable rendered by Lima;
    # the host launcher normalizes it when computing the same fingerprint.
    for name in _SCRIPTS:
        found = re.findall(r"{{.*?}}", _script(repo_root, name))
        if name == "provision-system.sh":
            assert found == ["{{.User}}"]
        else:
            assert found == []


@pytest.mark.unit
def test_user_script_links_exactly_the_mounted_paths(repo_root: Path):
    user_script = _script(repo_root, "provision-user.sh")

    assert _shared_rels_from_loop(user_script) == EXPECTED_SHARED_RELS
    assert 'DEVBOX_SRC_ROOT="${PARAM_SrcPath:-}"' in user_script
    assert 'src) target="$DEVBOX_SRC_ROOT" ;;' in user_script
    assert '.coderabbit) target="$HOME/.host-config/coderabbit" ;;' in user_script
    assert ".local/state/opencode)" in user_script
    assert 'target="$HOME/.host-config/local/state/devbox-opencode"' in user_script
    assert "seed-opencode-state.py" in user_script


@pytest.mark.unit
def test_provisioning_fingerprint_includes_opentunnel_state_script(repo_root: Path):
    user_script = _script(repo_root, "provision-user.sh")
    devbox = (repo_root / "lima" / "devbox").read_text()
    conftest = (repo_root / "tests" / "conftest.py").read_text()

    # Invoked after the OpenCode state seed, with the digest present in all
    # three computation sites. The "appended last, same order" property is
    # pinned by the cross-check in tests/unit/test_devbox_lima.py, which
    # executes `provisioning_fingerprint()` and compares it against the
    # conftest mirror.
    assert 'bash "$DEVBOX_REPO/lima/persist-opentunnel-state.sh"' in user_script
    assert "opentunnel_script_sha256" in user_script
    assert "opentunnel_sha" in devbox
    assert "persist-opentunnel-state.sh" in conftest


@pytest.mark.unit
def test_probe_checks_exactly_the_mounted_paths(repo_root: Path):
    probe = _script(repo_root, "probe-readiness.sh")

    assert _shared_rels_from_loop(probe) == EXPECTED_SHARED_RELS
    assert 'src) target="${PARAM_SrcPath:-}" ;;' in probe
    assert '.coderabbit) target="$HOME/.host-config/coderabbit" ;;' in probe
    assert (
        'state_seed_options="$(findmnt -rn -M "$state_seed_mount" -o OPTIONS)"' in probe
    )
    assert "knowledge base is not readable via canonical path" in probe


@pytest.mark.unit
def test_probe_requires_ruby_on_the_guest_path(repo_root: Path):
    assert "ruby" in _probe_required_tools(repo_root)


@pytest.mark.unit
def test_probe_requires_coderabbit_cli_on_the_guest_path(repo_root: Path):
    assert {"coderabbit", "cr"} <= _probe_required_tools(repo_root)


@pytest.mark.parametrize("tool", ["golangci-lint", "gocyclo"])
@pytest.mark.unit
def test_probe_requires_go_linters_on_the_guest_path(repo_root: Path, tool: str):
    assert tool in _probe_required_tools(repo_root)


@pytest.mark.parametrize("tool", ["actionlint", "yamllint"])
@pytest.mark.unit
def test_probe_requires_linters_on_the_guest_path(repo_root: Path, tool: str):
    assert tool in _probe_required_tools(repo_root)


@pytest.mark.parametrize(
    "tool", ["gcc", "g++", "make", "cmake", "gdb", "ninja", "pkg-config"]
)
@pytest.mark.unit
def test_probe_requires_c_cpp_toolchain_on_the_guest_path(repo_root: Path, tool: str):
    assert tool in _probe_required_tools(repo_root)


@pytest.mark.unit
def test_system_script_adds_user_to_kvm_and_libvirt_groups(repo_root: Path):
    system_script = _script(repo_root, "provision-system.sh")

    assert 'DEVBOX_USER="{{.User}}"' in system_script
    assert (
        'usermod --append --groups kvm,libvirt,docker "$DEVBOX_USER"' in system_script
    )


@pytest.mark.unit
def test_system_script_installs_qemu_img_for_nested_lima(repo_root: Path):
    packages = _base_packages(repo_root)

    assert re.search(r"^\s*qemu-img\s*$", packages, re.MULTILINE)


@pytest.mark.unit
def test_system_script_installs_rust_virtiofsd_for_nested_virtiofs(
    repo_root: Path,
):
    packages = _base_packages(repo_root)

    # #486: nested virtiofs evaluation and the recursive-tier check need the
    # Rust virtiofsd; Lima's Linux/QEMU virtiofs cannot use the
    # QEMU-packaged qemu-virtiofsd.
    assert re.search(r"^\s*virtiofsd\s*$", packages, re.MULTILINE)
    assert not re.search(r"^\s*qemu-virtiofsd\s*$", packages, re.MULTILINE)


@pytest.mark.unit
def test_system_script_installs_ruby_openssl_build_dependencies(repo_root: Path):
    packages = _base_packages(repo_root)
    for package in (
        "libffi-devel",
        "libyaml-devel",
        "perl-File-Compare",
        "perl-File-Copy",
        "perl-FindBin",
        "perl-IPC-Cmd",
        "zlib-ng-compat-devel",
    ):
        assert re.search(
            rf"^\s*{re.escape(package)}(?:\s+#.*)?\s*$",
            packages,
            re.MULTILINE,
        )


@pytest.mark.unit
def test_system_script_provisions_libvirt_for_minikube_kvm2(repo_root: Path):
    system_script = _script(repo_root, "provision-system.sh")
    packages = _base_packages(repo_root)
    for package in (
        "container-selinux",
        "libselinux-utils",
        "libvirt-client",
        "libvirt-daemon-config-network",
        "libvirt-daemon-kvm",
        "policycoreutils",
    ):
        assert re.search(rf"^\s*{re.escape(package)}\s*$", packages, re.MULTILINE)
    assert (
        "systemctl enable --now virtqemud.socket virtnetworkd.socket" in system_script
    )
    assert (
        'usermod --append --groups kvm,libvirt,docker "$DEVBOX_USER"' in system_script
    )


@pytest.mark.unit
def test_system_script_repairs_rootless_podman_selinux_contexts(repo_root: Path):
    system_script = _script(repo_root, "provision-system.sh")

    assert (
        'podman_graphroot="$DEVBOX_GUEST_HOME_REAL/.local/share/containers/storage"'
        in system_script
    )
    assert (
        'runuser -u "$DEVBOX_USER" -- mkdir -p "${podman_storage_paths[@]}"'
        in system_script
    )
    assert 'matchpathcon -V "$storage_path"' in system_script
    assert 'restorecon -RF "$podman_graphroot"' in system_script
    assert (
        "podman_context_stamp=/var/lib/devbox-vm/podman-storage-selinux.sha256"
        in system_script
    )
    assert "container-selinux" in system_script
    assert "refusing symlinked rootless Podman storage path" in system_script


@pytest.mark.unit
def test_system_script_installs_checksum_pinned_minikube(repo_root: Path):
    system_script = _script(repo_root, "provision-system.sh")

    assert 'MINIKUBE_VERSION="$(manifest_version minikube)"' in system_script
    assert 'manifest_artifact_version minikube "$arch"' in system_script
    assert 'manifest_integrity_fingerprint minikube "$arch"' in system_script
    assert (
        'artifact_integrity_matches minikube "$MINIKUBE_FINGERPRINT"' in system_script
    )
    assert (
        '"https://github.com/kubernetes/minikube/releases/download/${MINIKUBE_ARTIFACT_VERSION}/minikube-linux-${arch}"'
        in system_script
    )
    assert 'verify_download minikube "$arch" "$tmp/minikube"' in system_script
    assert 'install -m 0755 "$tmp/minikube" /usr/local/bin/minikube' in system_script
    assert 'record_artifact_integrity minikube "$MINIKUBE_FINGERPRINT"' in system_script


@pytest.mark.unit
def test_shared_package_logic_installs_and_verifies_manifest_pinned_ruby(
    repo_root: Path,
):
    system_script = _script(repo_root, "provision-system.sh")
    package_script = _base_packages(repo_root)
    for package in ("fedora-repos-archive", "rubypick"):
        assert re.search(
            rf"^\s*{re.escape(package)}(?:\s+#.*)?\s*$",
            package_script,
            re.MULTILINE,
        ), f"{package} must be installed from the shared package set"

    assert 'copy_repo_file lima/fedora-packages.sh "$fedora_packages_snapshot"' in (
        system_script
    )
    assert 'source "$fedora_packages_snapshot"' in system_script
    assert "devbox_install_fedora_packages vm" in system_script
    assert 'devbox_install_manifest_pinned_ruby "$MANIFEST"' in system_script

    function_definition = re.search(
        r"(?m)^\s*(?:function\s+)?require_ruby_package_available\s*\(\)\s*\{",
        package_script,
    )
    assert function_definition, (
        "the Ruby package preflight must be defined in the helper"
    )
    assert "provision-ruby.sh" not in system_script, (
        "the Ruby preflight must not be sourced from the writable checkout"
    )
    assert not re.search(
        r"(?m)^\s*(?:source|\.)\s+[\"']?\$\{?DEVBOX_REPO\}?/",
        system_script,
    ), "provisioning must not source helper code from the writable checkout"

    version_read = re.search(
        r'version="\$\(manifest_version ruby\)"',
        package_script,
    )
    assert version_read, "Ruby's version must come from the tool manifest"

    preflight = re.search(
        r'(?m)^[ \t]*require_ruby_package_available[ \t]+"\$\{version\}"[ \t]*$',
        package_script,
    )
    assert preflight, "the Ruby preflight must be a bare statement"
    assert len(re.findall(preflight.re.pattern, package_script)) == 1, (
        "the Ruby preflight must run once, only on a runtime mismatch"
    )
    assert function_definition.start() < preflight.start(), (
        "the Ruby preflight must be defined before it is called"
    )

    runtime_branch = re.search(
        r'(?m)^[ \t]*if \[\[ "\$ruby_output" != "ruby \$\{version\} "\* \]\]; then\n'
        r"(?P<body>.*?)^[ \t]*fi$",
        package_script,
        re.DOTALL,
    )
    assert runtime_branch, "the Ruby runtime mismatch branch is missing"
    assert runtime_branch.start() <= preflight.start() < runtime_branch.end(), (
        "the preflight must run only when the runtime version mismatches"
    )

    install = re.search(
        r"\bdnf\s+install\b[^\n]*(?:\\\n\s*[^\n]*)*"
        r'"ruby-\$\{version\}"',
        package_script,
    )
    assert install, "Ruby install must use a version-qualified Fedora package"
    assert preflight.start() < install.start(), (
        "Ruby package availability must be checked before the install transaction"
    )
    assert re.search(r"(?<![\w-])--allow-downgrade(?![\w-])", install.group(0)), (
        "Ruby install must allow downgrading to the manifest pin"
    )
    assert "--setopt=updates-archive.gpgcheck=1" in install.group(0), (
        "Ruby install must enable GPG checking for the updates-archive repository"
    )
    assert package_script.count("/usr/bin/ruby --version") == 2

    post_install = package_script[install.end() :]
    version_command = re.search(r"/usr/bin/ruby\s+--version\b", post_install)
    version_check = re.search(
        r'"\$ruby_output"\s*!=\s*"ruby \$\{version\} ',
        post_install,
    )
    assert version_command, "Ruby version must be checked after package installation"
    assert version_check, "Installed Ruby must be compared with the manifest pin"
    assert version_command.start() < version_check.start()


@pytest.mark.unit
def test_external_gcloud_rpm_skips_root_scriptlets(repo_root: Path):
    system_script = _script(repo_root, "provision-system.sh")

    assert "--setopt=tsflags=noscripts" in system_script


@pytest.mark.unit
def test_docker_ce_floats_signed_rpms_and_verifies_origin_and_identity(
    repo_root: Path,
):
    system_script = _script(repo_root, "provision-system.sh")
    user_script = _script(repo_root, "provision-user.sh")
    docker_preflight = _script(repo_root, "docker-ce-preflight.sh")
    manifest = _template(repo_root)
    docker_key = (repo_root / "lima/keys/docker-ce.asc").read_bytes()
    docker_key_sha256 = hashlib.sha256(docker_key).hexdigest()

    # Origin: the committed key and the signed Fedora stable repository.
    assert f"DOCKER_GPG_KEY_SHA256={docker_key_sha256}" in system_script
    assert "copy_repo_file lima/keys/docker-ce.asc" in system_script
    assert 'rpm --import "$docker_gpg_key_file"' in system_script
    for setting in (
        "[docker-ce-stable]",
        "baseurl=https://download.docker.com/linux/fedora/$releasever/$basearch/stable",
        "enabled=0",
        "gpgcheck=1",
        "repo_gpgcheck=1",
        "gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-docker-ce",
    ):
        assert f"\n{setting}\n" in system_script

    # The live manifest selects floating packages today: all three Docker tools
    # declare no Lima consumer, so their stored versions are not install pins.
    tool_versions = json.loads(
        (repo_root / LIMA_DIR / "tool-versions.json").read_text()
    )
    for tool in ("docker_ce", "containerd_io", "docker_buildx_plugin"):
        assert tool_versions["tools"][tool]["consumers"]["lima"] is False, tool
        # Legacy version metadata is retained for the rollback path.
        assert tool_versions["tools"][tool]["version"], tool

    assert (
        "docker_rpm_packages=(docker-ce docker-ce-cli containerd.io "
        "docker-buildx-plugin)" in system_script
    )
    assert "docker_rpms_installed()" in system_script
    assert 'rpm -q "$package" >/dev/null 2>&1 || return 1' in system_script

    # The live manifest selects the policy, and ambiguous flags fail closed
    # instead of guessing between pinned and floating installs.
    policy_function = _shell_function(system_script, "docker_rpm_policy")
    assert "false) floating=true" in policy_function
    assert "true) pinned=true" in policy_function
    assert "mixed consumers.lima flags" in policy_function
    assert "has no consumers.lima flag" in policy_function
    assert "invalid consumers.lima" in policy_function
    assert 'docker_rpm_mode="$(docker_rpm_policy)" || exit 1' in system_script

    policy_block = re.search(
        r'(?ms)^docker_rpm_mode="\$\(docker_rpm_policy\)" \|\| exit 1\n'
        r".*?^esac$",
        system_script,
    )
    assert policy_block, "missing Docker RPM policy dispatch"
    floating_match = re.search(
        r"(?ms)^  floating\)\n(.*?)^    ;;$", policy_block.group(0)
    )
    pinned_match = re.search(r"(?ms)^  pinned\)\n(.*?)^    ;;$", policy_block.group(0))
    assert floating_match, "missing floating Docker RPM branch"
    assert pinned_match, "missing legacy pinned Docker RPM branch"
    floating_branch = floating_match.group(1)
    pinned_branch = pinned_match.group(1)

    # Floating branch: unversioned names, resolved only when the set is
    # incomplete, and no exact version/epoch identity logic.
    assert "if ! docker_rpms_installed; then" in floating_branch
    assert "dnf install -y --enablerepo=docker-ce-stable" in floating_branch
    assert '"${docker_rpm_packages[@]}"' in floating_branch
    for floating_absent in (
        "manifest_version",
        "docker_legacy_pin_version",
        "--allow-downgrade",
        "docker_rpm_identity",
        "docker-ce-3:",
        "docker-ce-cli-1:",
        "containerd.io-${",
        "docker-buildx-plugin-0:",
    ):
        assert floating_absent not in floating_branch, floating_absent

    # Exact pins exist only in the all-true legacy branch, which restores
    # pre-#412 pin convergence for old live checkouts (including downgrades).
    # The dedicated reader keeps those records out of the generic Lima
    # consumer contract (consumers.lima: false in the current manifest).
    for pin_read in (
        "docker_legacy_pin_version docker_ce",
        "docker_legacy_pin_version containerd_io",
        "docker_legacy_pin_version docker_buildx_plugin",
    ):
        assert pin_read in pinned_branch
    for tool in ("docker_ce", "containerd_io", "docker_buildx_plugin"):
        assert f"manifest_version {tool}" not in system_script
    assert '"docker-ce-3:${docker_version}"' in pinned_branch
    assert '"docker-ce-cli-1:${docker_version}"' in pinned_branch
    assert '"containerd.io-${containerd_version}"' in pinned_branch
    assert '"docker-buildx-plugin-0:${docker_buildx_version}"' in pinned_branch
    assert pinned_branch.count("--allow-downgrade") == 1
    assert "docker_rpm_identity" in pinned_branch
    assert "do not match the live" in pinned_branch
    # The pin specs and downgrade are confined to the legacy branch.
    assert "--allow-downgrade" not in policy_block.group(0).replace(pinned_branch, "")
    rest_of_script = system_script.replace(pinned_branch, "")
    for pinned_only in (
        "docker-ce-3:",
        "docker-ce-cli-1:",
        "docker-buildx-plugin-0:",
    ):
        assert pinned_only not in rest_of_script, pinned_only

    assert "--setopt=install_weak_deps=False --setopt=tsflags=noscripts" in (
        system_script
    )
    # A boot with the complete set installed must not refresh or upgrade it.
    assert "dnf upgrade" not in system_script
    assert "dnf update" not in system_script
    assert "--refresh" not in system_script

    # Package identity and signing key are verified on every boot, even when
    # DNF installed nothing.
    assert f"DOCKER_RPM_SIGNING_KEY_ID={DOCKER_RPM_KEY_ID}" in system_script
    assert "verify_docker_rpm_origin()" in system_script
    assert system_script.index("if ! docker_rpms_installed; then") < (
        system_script.index("\nverify_docker_rpm_origin\n")
    )
    assert "rpm -q --queryformat '%{ARCH}'" in system_script
    assert "%{RSAHEADER:pgpsig}" in system_script
    # rpm prints several signature tags; take one match without a head pipeline
    # (a `grep | head` pipeline can fail under `set -o pipefail`).
    system_key_helper = _shell_function(system_script, "docker_rpm_signing_key_id")
    assert "grep -m1 -oE 'Key ID [0-9a-fA-F]{16}'" in system_key_helper
    assert "| head" not in system_key_helper
    legacy_pin_helper = _shell_function(system_script, "docker_legacy_pin_version")
    assert 'version="${version#v}"' in legacy_pin_helper
    assert "invalid legacy Docker pin" in legacy_pin_helper
    assert "is missing from the live" in legacy_pin_helper
    assert "manifest_integrity_policy" not in legacy_pin_helper
    assert "pinned Docker release key" in system_script
    assert "assert_rpm_owner /usr/bin/docker docker-ce-cli" in system_script
    assert "assert_rpm_owner /usr/bin/dockerd docker-ce" in system_script
    assert "assert_rpm_owner /usr/bin/containerd containerd.io" in system_script
    assert (
        "assert_rpm_owner /usr/libexec/docker/cli-plugins/docker-buildx "
        "docker-buildx-plugin" in system_script
    )
    assert "docker-ce-rootless-extras" not in system_script
    assert "rpm -q podman-docker" in system_script
    assert (
        'KIND_EXPERIMENTAL_PROVIDER="${KIND_EXPERIMENTAL_PROVIDER:-docker}"'
        in system_script
    )
    assert "Leave DOCKER_HOST unset" in system_script
    assert "getent group docker" in system_script
    assert "groupadd --system docker" in system_script
    assert (
        'usermod --append --groups kvm,libvirt,docker "$DEVBOX_USER"' in system_script
    )
    for unit in ("containerd.service", "docker.socket", "docker.service"):
        assert unit in system_script
        assert unit in docker_preflight
    assert "systemctl enable" in system_script
    assert "export DOCKER_HOST=" not in system_script
    assert "docker-ce-rootless-extras" not in user_script
    assert "dockerd-rootless" not in user_script
    assert "systemctl --user enable --now podman.socket" in user_script
    assert "systemctl --user" not in docker_preflight
    assert "systemctl is-active --quiet" in docker_preflight
    assert "systemctl is-enabled --quiet" in docker_preflight
    assert "MainPID" in docker_preflight and "docker.service" in docker_preflight
    assert "stat -c" in docker_preflight and "/proc/${daemon_pid}" in docker_preflight
    assert "rootful uid 0" in docker_preflight
    assert re.search(r"unset\s+[^\n]*\bDOCKER_CONTEXT\b", docker_preflight)
    assert re.search(r"unset\s+[^\n]*\bDOCKER_HOST\b", docker_preflight)
    assert "unix:///var/run/docker.sock" in docker_preflight
    assert "rootful Docker socket is missing" in docker_preflight
    assert "docker-ce-rootless-extras" not in docker_preflight
    assert "containerd.io" in docker_preflight
    assert "docker-buildx-plugin" in docker_preflight
    # Preflight rejects an unexpected source, package, or endpoint.
    assert f"DOCKER_CE_RPM_SIGNING_KEY_ID={DOCKER_RPM_KEY_ID}" in docker_preflight
    assert "DOCKER_CE_RPM_PACKAGES=(docker-ce docker-ce-cli containerd.io " in (
        docker_preflight
    )
    assert "rpm -q --queryformat '%{ARCH}'" in docker_preflight
    assert "%{RSAHEADER:pgpsig}" in docker_preflight
    preflight_key_helper = _shell_function(
        docker_preflight, "docker_ce_rpm_signing_key_id"
    )
    assert "grep -m1 -oE 'Key ID [0-9a-fA-F]{16}'" in preflight_key_helper
    assert "| head" not in preflight_key_helper
    assert "not the Docker release key" in docker_preflight
    assert "/etc/yum.repos.d/docker-ce.repo" in docker_preflight
    assert "/etc/pki/rpm-gpg/RPM-GPG-KEY-docker-ce" in docker_preflight
    assert "repo_gpgcheck=1" in docker_preflight
    assert "gpgcheck=1" in docker_preflight
    # The identity probe must clear caller overrides, pin the rootful socket,
    # and name the default context so a user currentContext cannot redirect it.
    unset_position = docker_preflight.index("unset DOCKER_HOST DOCKER_CONTEXT")
    export_position = docker_preflight.index(
        "export DOCKER_HOST='unix:///var/run/docker.sock'"
    )
    probe_position = docker_preflight.index("docker --context default version")
    assert unset_position < export_position < probe_position
    assert (
        "{{.Client.Version}}|{{.Server.Version}}|{{.Server.Arch}}|"
        "{{.Server.Platform.Name}}" in docker_preflight
    )
    assert "invalid client version" in docker_preflight
    assert "invalid server version" in docker_preflight
    assert "reported architecture" in docker_preflight
    assert "expected Docker Engine" in docker_preflight
    # The floating policy replaces both the version pin and the manifest read.
    assert ".tools.docker_ce.version" not in docker_preflight
    assert "containerd_io" not in docker_preflight
    assert "docker_rpms_changed=false" in system_script
    assert 'if [[ "$docker_rpms_changed" == true ]]; then' in system_script
    assert "systemctl restart containerd.service" in system_script
    assert "systemctl restart docker.service" in system_script
    assert "docker" in manifest["probes"][0]["description"].lower()


@pytest.mark.unit
def test_readiness_checks_distinct_docker_ce_and_podman_endpoints(
    repo_root: Path,
):
    probe = _script(repo_root, "probe-readiness.sh")
    inline_probe = _template(repo_root)["probes"][0]["script"]

    assert "/var/run/docker.sock" in probe
    assert "DOCKER_SOCKET=/var/run/docker.sock" in probe
    assert 'ROOTLESS_DOCKER_SOCKET="$RUNTIME_DIR/docker.sock"' in probe
    assert 'PODMAN_SOCKET="$RUNTIME_DIR/podman/podman.sock"' in probe
    assert "systemctl --user is-active --quiet docker.service" in probe
    assert "systemctl --user is-enabled --quiet docker.service" in probe
    assert "obsolete rootless Docker user unit is enabled or active" in probe
    assert "obsolete rootless Docker socket is present" in probe
    assert "for unit in containerd.service docker.socket docker.service; do" in probe
    assert 'systemctl is-active --quiet "$unit"' in probe
    assert 'systemctl is-enabled --quiet "$unit"' in probe
    assert "grep -qx docker" in probe
    assert "guest session lacks rootful docker-group access" in probe
    assert "the rootful Docker socket is not available" in probe
    assert "root:docker:660" in probe
    assert "the guest user cannot access the rootful Docker socket" in probe
    assert 'docker_daemon_uid" == 0' in probe
    assert "http://d/version" in probe
    assert '--unix-socket "$PODMAN_SOCKET" http://d/_ping' in probe
    assert "the separate rootless Podman API is not responding" in probe
    # Package identity and signing key replace the retired version pin.
    assert "for package in docker-ce docker-ce-cli containerd.io \\" in probe
    assert "docker-buildx-plugin; do" in probe
    assert "rpm -q --queryformat '%{ARCH}'" in probe
    assert 'docker_package_arch" == "$(uname -m)"' in probe
    assert "%{RSAHEADER:pgpsig}" in probe
    probe_key_helper = _shell_function(probe, "docker_rpm_signing_key_id")
    assert "grep -m1 -oE 'Key ID [0-9a-fA-F]{16}'" in probe_key_helper
    assert "| head" not in probe_key_helper
    # The key ID is a named constant shared with provisioning/preflight, and the
    # comparison must use that constant rather than an inline literal.
    comparison = '[[ "${docker_package_key,,}" == "$DOCKER_RPM_SIGNING_KEY_ID" ]]'
    for text in (probe, inline_probe):
        assert f"DOCKER_RPM_SIGNING_KEY_ID={DOCKER_RPM_KEY_ID}" in text
        assert comparison in text
        # No inline key literal comparison may remain.
        assert f"== {DOCKER_RPM_KEY_ID}" not in text
    assert "not Docker's release key; recreate the VM from a trusted template" in probe
    assert 'docker_server_os" == linux' in probe
    assert "Docker API at $DOCKER_SOCKET is not Docker Engine" in probe
    assert "expected_docker_arch=amd64" in probe
    assert "expected_docker_arch=arm64" in probe
    assert 'docker_server_arch" == "$expected_docker_arch"' in probe
    assert ".tools.docker_ce.version" not in probe


@pytest.mark.unit
def test_readiness_requires_minikube_and_libvirt_kvm2(repo_root: Path):
    probe = _script(repo_root, "probe-readiness.sh")

    assert "make minikube" in probe
    assert "virsh virt-host-validate" in probe
    assert 'getent group libvirt | grep -qw "$(id -un)"' in probe
    assert 'if ! virt_host_validation="$(virt-host-validate qemu 2>&1)"; then' in probe
    assert "printf '%s\\n' \"$virt_host_validation\" >&2" in probe
    assert "systemctl is-enabled --quiet virtqemud.socket" in probe
    assert "systemctl is-active --quiet virtqemud.socket" in probe
    assert "systemctl is-enabled --quiet virtnetworkd.socket" in probe
    assert "systemctl is-active --quiet virtnetworkd.socket" in probe
    assert "virsh -c qemu:///system list --all" in probe
    assert "virsh -c qemu:///system net-list --all" in probe
    assert "virt-host-validate qemu" in probe


@pytest.mark.unit
def test_system_script_stamps_limactl_integrity_without_running_it_as_root(
    repo_root: Path,
):
    system_script = _script(repo_root, "provision-system.sh")

    assert 'artifact_integrity_matches limactl "$LIMACTL_FINGERPRINT"' in system_script
    assert 'record_artifact_integrity limactl "$LIMACTL_FINGERPRINT"' in system_script
    assert 'verify_download limactl "$arch"' in system_script
    # limactl refuses to run as root, so provisioning cannot query its version.
    assert "/usr/local/bin/limactl --version" not in system_script


@pytest.mark.unit
def test_root_manifest_path_is_canonical_and_snapshotted(repo_root: Path):
    system_script = _script(repo_root, "provision-system.sh")

    assert 'DEVBOX_SRC_ROOT="$(realpath -e -- "$DEVBOX_SRC_ROOT")"' in system_script
    assert 'DEVBOX_REPO="$(realpath -e -- "$DEVBOX_REPO")"' in system_script
    assert '[[ -L "$MANIFEST_SOURCE" || ! -f "$MANIFEST_SOURCE" ]]' in system_script
    assert 'copy_repo_file lima/tool-versions.json "$MANIFEST"' in system_script
    assert "os.O_NOFOLLOW" in system_script
    assert "copy_repo_file lima/provision-tools.sh" in system_script


@pytest.mark.unit
def test_system_provisions_opencode_tmp_without_following_or_recursing(
    repo_root: Path, tmp_path: Path
):
    system_script = _script(repo_root, "provision-system.sh")
    match = re.search(
        r"/usr/bin/python3 -I -S - /tmp opencode 0 0 <<'PY'\n(.*?)\nPY",
        system_script,
        re.DOTALL,
    )
    assert match, "descriptor-safe /tmp/opencode provisioning helper is missing"
    setup_program = match.group(1)
    assert "os.O_NOFOLLOW" in setup_program
    assert "mnt_id:" in setup_program
    assert "mount_id(directory_fd) != parent_mount_id" in setup_program
    assert "os.fchown(directory_fd, owner_uid, owner_gid)" in setup_program
    assert "os.fchmod(directory_fd, 0o1777)" in setup_program
    assert setup_program.index("mount_id(directory_fd) != parent_mount_id") < (
        setup_program.index("os.fchown(directory_fd, owner_uid, owner_gid)")
    )
    setup_position = system_script.index("/usr/bin/python3 -I -S - /tmp opencode 0 0")
    builder_install_position = system_script.index(
        'as_toolbuilder /bin/bash "$tool_script_snapshot"'
    )
    assert setup_position < builder_install_position

    parent = tmp_path / "parent"
    parent.mkdir()

    def setup() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-",
                str(parent),
                "opencode",
                str(os.getuid()),
                str(os.getgid()),
            ],
            input=setup_program,
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )

    target = parent / "opencode"
    created = setup()
    assert created.returncode == 0, created.stderr
    created_stat = target.stat()
    assert created_stat.st_uid == os.getuid()
    assert created_stat.st_gid == os.getgid()
    assert stat.S_IMODE(created_stat.st_mode) == 0o1777

    preserved = target / "existing-content"
    preserved.write_text("leave existing entries untouched\n")
    target.chmod(0o700)
    repaired = setup()
    assert repaired.returncode == 0, repaired.stderr
    assert stat.S_IMODE(target.stat().st_mode) == 0o1777
    assert preserved.read_text() == "leave existing entries untouched\n"

    preserved.unlink()
    target.rmdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    marker = outside / "marker"
    marker.write_text("must not be changed\n")
    target.symlink_to(outside, target_is_directory=True)
    symlinked = setup()
    assert symlinked.returncode != 0
    assert "symlink" in symlinked.stderr
    assert marker.read_text() == "must not be changed\n"

    target.unlink()
    target.write_text("not a directory\n")
    non_directory = setup()
    assert non_directory.returncode != 0
    assert "not a directory" in non_directory.stderr
    assert target.read_text() == "not a directory\n"


@pytest.mark.unit
def test_root_snapshot_copy_rejects_symlinks(repo_root: Path, tmp_path: Path):
    system_script = _script(repo_root, "provision-system.sh")
    match = re.search(r"<<'PY'\n(.*?)\nPY\n}", system_script, re.DOTALL)
    assert match, "safe repository-copy Python helper is missing"
    copier = match.group(1)

    repo = tmp_path / "repo"
    lima = repo / "lima"
    lima.mkdir(parents=True)
    source = lima / "tool-versions.json"
    source.write_text('{"tools": {}}\n')
    output = tmp_path / "snapshot.json"

    def copy(relative: str):
        return subprocess.run(
            [sys.executable, "-I", "-S", "-", str(repo), relative, str(output)],
            input=copier,
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )

    copied = copy("lima/tool-versions.json")
    assert copied.returncode == 0, copied.stderr
    assert output.read_text() == source.read_text()

    symlink_target = tmp_path / "outside.json"
    symlink_target.write_text('{"secret": true}\n')
    source.unlink()
    source.symlink_to(symlink_target)
    rejected_file_link = copy("lima/tool-versions.json")
    assert rejected_file_link.returncode != 0

    source.unlink()
    os.mkfifo(source)
    rejected_fifo = copy("lima/tool-versions.json")
    assert rejected_fifo.returncode != 0

    source.unlink()
    lima.rmdir()
    real_lima = tmp_path / "real-lima"
    real_lima.mkdir()
    (real_lima / "provision-tools.sh").write_text("safe\n")
    (repo / "lima").symlink_to(real_lima, target_is_directory=True)
    rejected_directory_link = copy("lima/provision-tools.sh")
    assert rejected_directory_link.returncode != 0


@pytest.mark.unit
def test_provisioning_stamps_do_not_use_guest_writable_system_directory(
    repo_root: Path,
):
    system_script = _script(repo_root, "provision-system.sh")
    user_script = _script(repo_root, "provision-user.sh")

    assert "install -d -m 0755 -o root -g root /var/lib/devbox-vm" in system_script
    assert "mktemp /var/lib/devbox-vm/system-provision.sha256.XXXXXX" in system_script
    assert (
        'fingerprint_file="$HOME/.local/share/devbox-toolchain/provisioning.fingerprint"'
        in user_script
    )
    assert "/var/lib/devbox-vm/provisioning.fingerprint" not in user_script


@pytest.mark.unit
def test_repository_wrappers_are_staged_without_root_privileges(repo_root: Path):
    system_script = _script(repo_root, "provision-system.sh")
    user_script = _script(repo_root, "provision-user.sh")

    assert 'as_toolbuilder /bin/bash "$tool_script_snapshot"' in system_script
    assert '"/var/lib/devbox-vm/tool-assets/check_toolchain.py"' in user_script
    assert '"/var/lib/devbox-vm/tool-assets/devbox-go"' in user_script


@pytest.mark.unit
def test_rootless_bridge_setup_keeps_loopback_routing_disabled(repo_root: Path):
    system_script = _script(repo_root, "provision-system.sh")
    probe = _script(repo_root, "probe-readiness.sh")

    assert "net.ipv4.conf.default.route_localnet = 1" not in system_script
    assert "check_sysctl net.ipv4.conf.default.route_localnet 0" in probe


@pytest.mark.unit
def test_red_hat_internal_ca_trust_is_provisioned_for_guest_tools(repo_root: Path):
    system_script = _script(repo_root, "provision-system.sh")
    source_wrapper = (repo_root / "lima" / "run-the-source-mcp.sh").read_text()

    assert 'copy_repo_file "lima/certs/$cert" "$ca_snapshot"' in system_script
    assert "'.trust_anchors[$cert]'" in system_script
    assert "sha256sum -c -" in system_script
    assert "update-ca-trust" in system_script
    assert "SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt" in system_script
    assert "REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt" in system_script
    assert "SSL_CERT_FILE" in source_wrapper
    assert "REQUESTS_CA_BUNDLE" in source_wrapper
    for name in (
        "redhat-ipa-ca.crt",
        "redhat-rhcsv2-ca.crt",
        "redhat-root-ca.crt",
    ):
        certificate = repo_root / "lima" / "certs" / name
        assert "-----BEGIN CERTIFICATE-----" in certificate.read_text()


@pytest.mark.unit
def test_probe_requires_an_l2_credential_free_opencode_data_directory(
    repo_root: Path,
):
    probe = _script(repo_root, "probe-readiness.sh")
    embedded = _template(repo_root)["probes"][0]["script"]

    # Lima embeds the probe inline. Both copies must carry the guard.
    for label, text in (("probe-readiness.sh", probe), ("embedded probe", embedded)):
        assert '!= "L1"' in text, label
        assert "${PARAM_RepoPath:-}/lima/miro-credential-status.sh" in text, label
        assert '"$status_script" --require-absent' in text, label
        assert "L2 VM must not receive OpenCode credentials" in text, label
        # The guard must run after the shared-mount verification loop, so the
        # data mount is known live before its contents are inspected.
        loop_start = text.index("for rel in")
        loop_end = text.index("\ndone\n", loop_start)
        guard = text.index('"$status_script" --require-absent')
        assert guard > loop_end, label


@pytest.mark.unit
def test_readiness_guard_blocks_l2_without_credentials(repo_root: Path, tmp_path: Path):
    probe = _script(repo_root, "probe-readiness.sh")
    start = probe.index('if [[ "$(cat -- "$VM_LEVEL_FILE")" != "L1" ]]; then')
    end = probe.index("\nfi\n", start) + len("\nfi\n")
    guard = probe[start:end]

    def run_guard(case: str, level: str, script_exit: int | None):
        case_dir = tmp_path / case
        case_dir.mkdir()
        vm_level = case_dir / "vm-level"
        vm_level.write_text(f"{level}\n")
        repo = case_dir / "repo"
        marker = case_dir / "status-script-called"
        if script_exit is not None:
            status_script = repo / "lima" / "miro-credential-status.sh"
            status_script.parent.mkdir(parents=True)
            status_script.write_text(
                f'#!/bin/bash\ntouch "{marker}"\nexit {script_exit}\n'
            )
            status_script.chmod(0o755)
        harness = case_dir / "harness.sh"
        harness.write_text(
            "#!/bin/bash\n"
            'fail() { echo "devbox readiness: $*" >&2; exit 1; }\n'
            f'VM_LEVEL_FILE="{vm_level}"\n'
            f'PARAM_RepoPath="{repo}"\n'
            f"{guard}\n"
            "exit 0\n"
        )
        result = subprocess.run(
            ["bash", str(harness)],
            capture_output=True,
            text=True,
            check=False,
        )
        return result, repo, marker

    l1_result, _, l1_marker = run_guard("l1", "L1", 0)
    assert l1_result.returncode == 0
    assert not l1_marker.exists()

    l2_ok_result, _, l2_ok_marker = run_guard("l2-ok", "L2", 0)
    assert l2_ok_result.returncode == 0
    assert l2_ok_marker.exists()

    l2_fail_result, _, _ = run_guard("l2-fail", "L2", 1)
    assert l2_fail_result.returncode == 1
    assert "L2 VM must not receive OpenCode credentials" in l2_fail_result.stderr

    l2_missing_result, missing_repo, _ = run_guard("l2-missing", "L2", None)
    assert l2_missing_result.returncode == 1
    assert "cannot run" in l2_missing_result.stderr
    assert str(missing_repo / "lima" / "miro-credential-status.sh") in (
        l2_missing_result.stderr
    )


@pytest.mark.unit
def test_verify_script_orders_stop_before_recreate_and_never_selects_values(
    repo_root: Path,
):
    script = (
        repo_root / "scripts" / "verify-miro-credential-persistence.sh"
    ).read_text()

    assert script.index('"$repo_root/devbox" --stop') < script.index(
        "\nrun_recreate_probe\n"
    )
    probe_fn = _shell_function(script, "run_probe")
    recreate_fn = _shell_function(script, "run_recreate_probe")
    assert "--recreate bash -lc" in probe_fn + recreate_fn
    assert "SELECT value" not in script
    assert "select value" not in script
    assert "SELECT *" not in script
    assert "select *" not in script
    assert ".value" not in script
    assert "miro-credential-status.sh" in script
    assert "user_who_am_i" in script
    # The script refuses to run inside a managed guest.
    assert "/etc/devbox/vm-level" in script
    assert "host-side" in script
