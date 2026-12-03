"""Unit tests for lima/miro-credential-status.sh.

The script reports how many OAuth credential rows the OpenCode database
holds. It must never print credential material, not even on failure.
"""

import re
import sqlite3
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

FAKE_SECRET = "fake-miro-access-token-DO-NOT-LEAK"  # pragma: allowlist secret
STATUS_LINE = re.compile(
    r"^miro-credential-status: database=(absent|present) rows=([0-9]+)\n$"
)


def _script(repo_root: Path) -> Path:
    path = repo_root / "lima" / "miro-credential-status.sh"
    assert path.is_file(), path
    return path


def _run(repo_root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(_script(repo_root)), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _make_database(path: Path, values: list[str] | None) -> None:
    with sqlite3.connect(path) as connection:
        if values is None:
            connection.execute("CREATE TABLE other_table (id INTEGER)")
            return
        connection.execute(
            "CREATE TABLE credential (id INTEGER PRIMARY KEY, label TEXT, value TEXT)"
        )
        connection.executemany(
            "INSERT INTO credential (label, value) VALUES (?, ?)",
            [("miro", value) for value in values],
        )


def _assert_status_line(result: subprocess.CompletedProcess, expected: str) -> None:
    match = STATUS_LINE.match(result.stdout)
    assert match, f"unexpected stdout: {result.stdout!r}"
    assert result.stdout == expected
    assert FAKE_SECRET not in result.stdout
    assert FAKE_SECRET not in result.stderr


def test_two_credential_rows_default_mode(repo_root: Path, tmp_path: Path):
    database = tmp_path / "opencode.db"
    _make_database(database, [FAKE_SECRET, FAKE_SECRET])

    result = _run(repo_root, "--database", str(database))

    assert result.returncode == 0
    _assert_status_line(result, "miro-credential-status: database=present rows=2\n")


def test_two_credential_rows_require_absent(repo_root: Path, tmp_path: Path):
    database = tmp_path / "opencode.db"
    _make_database(database, [FAKE_SECRET, FAKE_SECRET])

    result = _run(repo_root, "--database", str(database), "--require-absent")

    assert result.returncode == 1
    _assert_status_line(result, "miro-credential-status: database=present rows=2\n")


def test_zero_credential_rows_default_mode(repo_root: Path, tmp_path: Path):
    database = tmp_path / "opencode.db"
    _make_database(database, [])

    result = _run(repo_root, "--database", str(database))

    assert result.returncode == 3
    _assert_status_line(result, "miro-credential-status: database=present rows=0\n")


def test_zero_credential_rows_require_absent(repo_root: Path, tmp_path: Path):
    database = tmp_path / "opencode.db"
    _make_database(database, [])

    result = _run(repo_root, "--database", str(database), "--require-absent")

    assert result.returncode == 0
    _assert_status_line(result, "miro-credential-status: database=present rows=0\n")


def test_database_without_credential_table(repo_root: Path, tmp_path: Path):
    database = tmp_path / "opencode.db"
    _make_database(database, None)

    default_result = _run(repo_root, "--database", str(database))

    assert default_result.returncode == 3
    _assert_status_line(
        default_result, "miro-credential-status: database=present rows=0\n"
    )


def test_database_without_credential_table_require_absent_fails_closed(
    repo_root: Path, tmp_path: Path
):
    database = tmp_path / "opencode.db"
    _make_database(database, None)

    result = _run(repo_root, "--database", str(database), "--require-absent")

    assert result.returncode == 2
    assert result.stdout == ""
    assert result.stderr.strip()
    assert "credential" in result.stderr
    assert FAKE_SECRET not in result.stderr


def test_missing_database(repo_root: Path, tmp_path: Path):
    database = tmp_path / "does-not-exist.db"

    default_result = _run(repo_root, "--database", str(database))
    require_absent_result = _run(
        repo_root, "--database", str(database), "--require-absent"
    )

    assert default_result.returncode == 3
    _assert_status_line(
        default_result, "miro-credential-status: database=absent rows=0\n"
    )
    assert require_absent_result.returncode == 0
    _assert_status_line(
        require_absent_result, "miro-credential-status: database=absent rows=0\n"
    )


def test_corrupt_database_fails_closed(repo_root: Path, tmp_path: Path):
    database = tmp_path / "opencode.db"
    # The file contains the fake secret. The error path must not leak it.
    database.write_bytes(b"not a sqlite database\x00\x01" + FAKE_SECRET.encode())

    default_result = _run(repo_root, "--database", str(database))
    require_absent_result = _run(
        repo_root, "--database", str(database), "--require-absent"
    )

    assert default_result.returncode == 2
    assert require_absent_result.returncode == 2
    for result in (default_result, require_absent_result):
        assert result.stdout == ""
        assert result.stderr.strip()
        assert FAKE_SECRET not in result.stdout
        assert FAKE_SECRET not in result.stderr


def test_database_path_that_is_a_directory_fails_closed(
    repo_root: Path, tmp_path: Path
):
    database = tmp_path / "opencode.db"
    database.mkdir()

    default_result = _run(repo_root, "--database", str(database))
    require_absent_result = _run(
        repo_root, "--database", str(database), "--require-absent"
    )

    assert default_result.returncode == 2
    assert require_absent_result.returncode == 2
    for result in (default_result, require_absent_result):
        assert result.stdout == ""
        assert result.stderr.strip()


def test_usage_error_exits_2(repo_root: Path):
    result = _run(repo_root, "--no-such-option")

    assert result.returncode == 2
    assert result.stdout == ""
