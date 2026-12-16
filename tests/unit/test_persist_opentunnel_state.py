"""Unit tests for lima/persist-opentunnel-state.sh."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "lima" / "persist-opentunnel-state.sh"
STATE_ROOT = Path(".host-config/local/state/devbox-opencode")
TARGET = STATE_ROOT / "opentunnel"
LINK = Path(".local/share/opentunnel")


def run_script(home: Path) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(home), "PATH": os.environ["PATH"]}
    return subprocess.run(
        ["bash", str(SCRIPT)],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )


def make_state_root(home: Path) -> Path:
    root = home / STATE_ROOT
    root.mkdir(parents=True)
    return root


def make_vm_local(home: Path) -> Path:
    local = home / LINK
    local.mkdir(parents=True)
    return local


def make_target(home: Path) -> Path:
    target = home / TARGET
    target.mkdir(parents=True)
    return target


def mode_of(path: Path) -> int:
    return os.stat(path).st_mode & 0o777


@pytest.mark.unit
def test_fresh_provision_creates_target_and_link(tmp_path: Path):
    make_state_root(tmp_path)

    result = run_script(tmp_path)

    assert result.returncode == 0, result.stderr
    target = tmp_path / TARGET
    assert target.is_dir()
    assert mode_of(target) == 0o700
    link = tmp_path / LINK
    assert link.is_symlink()
    assert os.readlink(link) == str(target)


@pytest.mark.unit
def test_issued_shape_migration_preserves_bytes_and_modes(tmp_path: Path):
    make_state_root(tmp_path)
    local = make_vm_local(tmp_path)
    files = {
        "tunnel.json": b'{"hostname":"test-hostname"}',
        "token": b"test-token",
        "private-key.pem": b"test-private-key",
        "certificate.pem": b"test-certificate",
        "chain.pem": b"test-chain",
    }
    for name, content in files.items():
        (local / name).write_bytes(content)
    os.chmod(local / "private-key.pem", 0o600)

    result = run_script(tmp_path)

    assert result.returncode == 0, result.stderr
    target = tmp_path / TARGET
    for name, content in files.items():
        assert (target / name).read_bytes() == content
    assert mode_of(target / "private-key.pem") == 0o600
    link = tmp_path / LINK
    assert link.is_symlink()
    assert os.readlink(link) == str(target)


@pytest.mark.unit
def test_pending_shape_migrates_cleanly(tmp_path: Path):
    make_state_root(tmp_path)
    make_vm_local(tmp_path).joinpath("pending.json").write_text('{"pending":true}')

    result = run_script(tmp_path)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / TARGET / "pending.json").read_text() == '{"pending":true}'
    assert (tmp_path / LINK).is_symlink()


@pytest.mark.unit
def test_dotfiles_migrate(tmp_path: Path):
    make_state_root(tmp_path)
    make_vm_local(tmp_path).joinpath(".hidden-state").write_text("hidden")

    result = run_script(tmp_path)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / TARGET / ".hidden-state").read_text() == "hidden"
    assert (tmp_path / LINK).is_symlink()


@pytest.mark.unit
def test_nonempty_target_and_vm_local_dir_fails_closed(tmp_path: Path):
    state_root = make_state_root(tmp_path)
    target = state_root / "opentunnel"
    target.mkdir()
    (target / "tunnel.json").write_text('{"hostname":"persisted"}')
    local = make_vm_local(tmp_path)
    (local / "tunnel.json").write_text('{"hostname":"vm-local"}')

    result = run_script(tmp_path)

    assert result.returncode != 0
    assert str(target) in result.stderr
    assert str(local) in result.stderr
    assert (target / "tunnel.json").read_text() == '{"hostname":"persisted"}'
    assert (local / "tunnel.json").read_text() == '{"hostname":"vm-local"}'
    assert not (tmp_path / LINK).is_symlink()


@pytest.mark.unit
def test_nonempty_target_without_vm_local_dir_succeeds(tmp_path: Path):
    state_root = make_state_root(tmp_path)
    target = state_root / "opentunnel"
    target.mkdir()
    (target / "tunnel.json").write_text('{"hostname":"persisted"}')

    result = run_script(tmp_path)

    assert result.returncode == 0, result.stderr
    assert (target / "tunnel.json").read_text() == '{"hostname":"persisted"}'
    link = tmp_path / LINK
    assert link.is_symlink()
    assert os.readlink(link) == str(target)


@pytest.mark.unit
def test_symlink_already_pointing_at_target_is_idempotent(tmp_path: Path):
    make_state_root(tmp_path)
    target = make_target(tmp_path)
    share = tmp_path / ".local/share"
    share.mkdir(parents=True)
    (tmp_path / LINK).symlink_to(target)

    result = run_script(tmp_path)

    assert result.returncode == 0, result.stderr
    assert os.readlink(tmp_path / LINK) == str(target)


@pytest.mark.unit
@pytest.mark.parametrize("dangling", [False, True])
def test_symlink_pointing_elsewhere_fails_closed(tmp_path: Path, dangling: bool):
    make_state_root(tmp_path)
    share = tmp_path / ".local/share"
    share.mkdir(parents=True)
    if dangling:
        elsewhere = tmp_path / "nonexistent-elsewhere"
    else:
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
    (tmp_path / LINK).symlink_to(elsewhere)

    result = run_script(tmp_path)

    assert result.returncode != 0
    assert (tmp_path / LINK).is_symlink()
    assert os.readlink(tmp_path / LINK) == str(elsewhere)


@pytest.mark.unit
def test_regular_file_at_link_path_fails_closed(tmp_path: Path):
    make_state_root(tmp_path)
    share = tmp_path / ".local/share"
    share.mkdir(parents=True)
    link = tmp_path / LINK
    link.write_text("not a directory")

    result = run_script(tmp_path)

    assert result.returncode != 0
    assert link.read_text() == "not a directory"


@pytest.mark.unit
def test_empty_vm_local_dir_is_removed_and_linked(tmp_path: Path):
    make_state_root(tmp_path)
    make_vm_local(tmp_path)

    result = run_script(tmp_path)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / LINK).is_symlink()
    assert os.readlink(tmp_path / LINK) == str(tmp_path / TARGET)


@pytest.mark.unit
def test_correct_symlink_with_nonempty_target_is_idempotent(tmp_path: Path):
    make_state_root(tmp_path)
    target = make_target(tmp_path)
    (target / "tunnel.json").write_text('{"hostname":"persisted"}')
    share = tmp_path / ".local/share"
    share.mkdir(parents=True)
    (tmp_path / LINK).symlink_to(target)

    result = run_script(tmp_path)

    assert result.returncode == 0, result.stderr
    assert os.readlink(tmp_path / LINK) == str(target)
    assert (target / "tunnel.json").read_text() == '{"hostname":"persisted"}'


@pytest.mark.unit
def test_empty_vm_local_dir_with_nonempty_target_fails_closed(tmp_path: Path):
    make_state_root(tmp_path)
    target = make_target(tmp_path)
    os.chmod(target, 0o755)
    (target / "tunnel.json").write_text('{"hostname":"persisted"}')
    local = make_vm_local(tmp_path)

    result = run_script(tmp_path)

    assert result.returncode != 0
    assert target.is_dir() and not target.is_symlink()
    assert (target / "tunnel.json").read_text() == '{"hostname":"persisted"}'
    # The refuse path must not modify the persistent side, including modes.
    assert mode_of(target) == 0o755
    assert local.is_dir()
    assert not (tmp_path / LINK).is_symlink()


@pytest.mark.unit
def test_profile_subdirectory_migrates_with_modes(tmp_path: Path):
    make_state_root(tmp_path)
    local = make_vm_local(tmp_path)
    profile = local / "default"
    profile.mkdir()
    (profile / "tunnel.json").write_text('{"hostname":"test-hostname"}')
    key = profile / "private-key.pem"
    key.write_text("test-private-key")
    os.chmod(key, 0o600)

    result = run_script(tmp_path)

    assert result.returncode == 0, result.stderr
    migrated = tmp_path / TARGET / "default"
    assert (migrated / "tunnel.json").read_text() == '{"hostname":"test-hostname"}'
    assert mode_of(migrated / "private-key.pem") == 0o600
    assert (tmp_path / LINK).is_symlink()


@pytest.mark.unit
def test_symlink_at_target_fails_closed_without_writing_through(tmp_path: Path):
    make_state_root(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    target = tmp_path / TARGET
    target.symlink_to(elsewhere, target_is_directory=True)

    result = run_script(tmp_path)

    assert result.returncode != 0
    assert target.is_symlink()
    assert list(elsewhere.iterdir()) == []
    assert not (tmp_path / LINK).exists()


@pytest.mark.unit
def test_failed_move_reports_recovery_and_preserves_source(tmp_path: Path):
    make_state_root(tmp_path)
    make_target(tmp_path)
    local = make_vm_local(tmp_path)
    key = local / "private-key.pem"
    key.write_text("test-private-key")

    stub = tmp_path / "stub"
    stub.mkdir()
    mv_stub = stub / "mv"
    mv_stub.write_text("#!/bin/bash\nexit 1\n")
    mv_stub.chmod(0o755)
    env = {
        "HOME": str(tmp_path),
        "PATH": f"{stub}:{os.environ['PATH']}",
    }
    result = subprocess.run(
        ["bash", str(SCRIPT)],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )

    assert result.returncode != 0
    assert "nothing was deleted" in result.stderr
    assert key.read_text() == "test-private-key"
    assert not (tmp_path / LINK).is_symlink()


@pytest.mark.unit
def test_missing_state_mount_root_fails_closed(tmp_path: Path):
    result = run_script(tmp_path)

    assert result.returncode != 0
    assert str(tmp_path / STATE_ROOT) in result.stderr
    assert not (tmp_path / LINK).exists()
