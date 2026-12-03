"""VM OpenCode runtime config generation and pinned-schema checks."""

import json
import os
import shutil
import signal
import socket
import subprocess
import time
from pathlib import Path

import pytest

from tests.conftest import run_in_process_group


def _generated_config(repo_root: Path, env: dict[str, str]) -> tuple[dict, str]:
    result = subprocess.run(
        ["python3", str(repo_root / "lima/opencode_config.py")],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return json.loads(result.stdout), result.stdout


def _user_global_enmaas_config() -> dict[str, object]:
    return {
        "$schema": "https://opencode.ai/config.json",
        "providers": {
            "anthropic": {
                "env": [],
                "settings": {
                    "baseURL": "{env:ENMAAS_URL}",
                    "apiKey": "{env:ENMAAS_API_KEY}",
                },
            },
            "openai": {
                "env": [],
                "settings": {
                    "baseURL": "{env:ENMAAS_URL}",
                    "apiKey": "{env:ENMAAS_API_KEY}",
                },
                "models": {
                    "rits/zai-org/glm-5-3": {
                        "name": "GLM 5.3 (curvebender)",
                        "limit": {"context": 262000, "output": 128000},
                        "capabilities": {
                            "tools": True,
                            "input": ["text"],
                            "output": ["text"],
                        },
                        "variants": [
                            {"id": "low", "settings": {"effort": "low"}},
                            {"id": "high", "settings": {"effort": "high"}},
                            {"id": "max", "settings": {"effort": "max"}},
                        ],
                    }
                },
            },
        },
    }


@pytest.mark.unit
def test_vm_config_baseline_and_no_github_mcp(
    repo_root: Path, isolated_env: dict[str, str]
):
    config, _ = _generated_config(repo_root, isolated_env)

    assert config["$schema"] == "https://opencode.ai/config.json"
    assert config["experimental"]["policies"] == [
        {"action": "provider.use", "resource": "github-copilot", "effect": "deny"},
        {"action": "provider.use", "resource": "gitlab", "effect": "deny"},
    ]
    assert {
        "action": "external_directory",
        "resource": "/root/*",
        "effect": "deny",
    } in config["permissions"]
    assert {
        "action": "external_directory",
        "resource": "/sandbox/*",
        "effect": "allow",
    } not in config["permissions"]
    assert {"action": "websearch", "resource": "*", "effect": "allow"} in config[
        "permissions"
    ]
    assert "providers" not in config
    assert config["mcp"]["servers"] == {
        "miro": {
            "type": "remote",
            "url": "https://mcp.miro.com/",
            "oauth": {},
            "disabled": False,
        },
        "semble": {"type": "local", "command": ["semble"], "disabled": False},
    }
    miro = config["mcp"]["servers"]["miro"]
    assert "headers" not in miro
    assert "scope" not in miro["oauth"]
    assert "websearch" not in config


@pytest.mark.unit
def test_vm_config_gates_credentials_and_serializes_references_only(
    repo_root: Path, isolated_env: dict[str, str]
):
    secrets = {
        "CONTEXT7_API_KEY": "mock-context7-secret",  # pragma: allowlist secret
        "TAVILY_API_KEY": "mock-tavily-secret",  # pragma: allowlist secret
        "IGLOO_MCP_COMMUNITY": "mock-community",
        "IGLOO_MCP_COMMUNITY_KEY": "mock-community-key",  # pragma: allowlist secret
        "IGLOO_MCP_APP_PASS": "mock-app-pass",  # pragma: allowlist secret
        "IGLOO_MCP_APP_ID": "mock-app-id",
        "IGLOO_MCP_USERNAME": "mock-user",
        "IGLOO_MCP_PASSWORD": "mock-password",  # pragma: allowlist secret
        "ENMAAS_URL": "https://enmaas.example/v1",
        "ENMAAS_API_KEY": "mock-enmaas-secret",  # pragma: allowlist secret
    }
    env = isolated_env | secrets

    config, serialized = _generated_config(repo_root, env)

    assert set(config["mcp"]["servers"]) == {"miro", "semble", "context7", "the-source"}
    assert config["mcp"]["servers"]["context7"]["headers"] == {
        "Authorization": "Bearer {env:CONTEXT7_API_KEY}"
    }
    source_env = config["mcp"]["servers"]["the-source"]["environment"]
    assert config["mcp"]["servers"]["the-source"]["command"] == [
        "bash",
        str(repo_root / "lima/run-the-source-mcp.sh"),
    ]
    assert source_env["IGLOO_MCP_PASSWORD"] == "{env:IGLOO_MCP_PASSWORD}"
    assert config["websearch"] == {"provider": "tavily"}
    assert "providers" not in config
    assert "rits/zai-org/glm-5-3" not in serialized
    assert all(value not in serialized for value in secrets.values())
    assert "github" not in config["mcp"]["servers"]


@pytest.mark.unit
@pytest.mark.parametrize("present_name", ["ENMAAS_URL", "ENMAAS_API_KEY"])
def test_vm_config_requires_complete_credential_groups(
    present_name: str, repo_root: Path, isolated_env: dict[str, str]
):
    partial_value = (
        "https://enmaas.example/v1"
        if present_name == "ENMAAS_URL"
        else "partial-enmaas-key"  # pragma: allowlist secret
    )
    env = isolated_env | {
        "IGLOO_MCP_COMMUNITY": "community",
        "IGLOO_MCP_PASSWORD": "partial-password",  # pragma: allowlist secret
        present_name: partial_value,
    }

    config, serialized = _generated_config(repo_root, env)

    assert "the-source" not in config["mcp"]["servers"]
    assert "providers" not in config
    assert "ENMAAS_API_KEY" not in serialized
    assert partial_value not in serialized


@pytest.mark.unit
@pytest.mark.parametrize(
    "url",
    [
        "http://enmaas.example/v1",
        "https://",
        "https://enmaas.example:bad/v1",
        "https://enmaas.example:65536/v1",
        "https://enmaas.example:0/v1",
        "https://bad host/v1",
        "https://[::::]/v1",
        "https://[127.0.0.1]/v1",
        "https://[fe80::1%25eth0]/v1",
        "https://enmaas.example/v1 path",
        "https://enmaas.example/v1%zz",
        "https://enmaas.example/v1?query=%G0",
        "https://enmaas.example/v1\tpath",
        "https://enmaas.example/v1\u00a0path",
        "https://enmaas.example/v1\u0085path",
        "https://2130706433/v1",
        "https://0177.0.0.1/v1",
        "https://0x7f000001/v1",
        "https://enmaas.123/v1",
        "https://enmaas.0x12/v1",
        "https://0x/v1",
        "https://0x.0.0.1/v1",
    ],
)
def test_vm_config_rejects_non_https_or_invalid_enmaas_endpoint(
    url: str, repo_root: Path, isolated_env: dict[str, str]
):
    api_key = "insecure-endpoint-key"  # pragma: allowlist secret
    env = isolated_env | {"ENMAAS_URL": url, "ENMAAS_API_KEY": api_key}
    result = subprocess.run(
        ["python3", str(repo_root / "lima/opencode_config.py")],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode != 0
    assert "ENMAAS_URL must be a valid HTTPS URL" in result.stderr
    assert api_key not in result.stdout
    assert api_key not in result.stderr


Capture = tuple[dict[str, str], list[str]]


def _run_the_source_wrapper(
    repo_root: Path,
    isolated_env: dict[str, str],
    tmp_path: Path,
    extra_env: dict[str, str],
) -> dict[str, Capture]:
    """Run the wrapper with capture scripts for the uv and igloo-mcp children."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    capture_paths = {
        "uv": tmp_path / "uv-capture.txt",
        "mcp": tmp_path / "mcp-capture.txt",
    }

    def write_capture_script(path: Path, capture: Path) -> None:
        path.write_text(
            "#!/usr/bin/env bash\n"
            "{ env; printf '%s\\n' '--ARGS--'; "
            "if [[ $# -gt 0 ]]; then printf '<%s>\\n' \"$@\"; fi; } "
            f">{str(capture)!r}\n"
        )
        path.chmod(path.stat().st_mode | 0o111)

    write_capture_script(bin_dir / "uv", capture_paths["uv"])
    mcp_venv = (
        Path(isolated_env["HOME"]) / ".local/state/devbox-toolchain/the-source-mcp"
    )
    mcp = mcp_venv / "bin/igloo-mcp"
    mcp.parent.mkdir(parents=True)
    write_capture_script(mcp, capture_paths["mcp"])

    env = (
        isolated_env
        | extra_env
        | {
            "PATH": f"{bin_dir}:{isolated_env['PATH']}",
            "IGLOO_MCP_COMMUNITY": "mock-community",
            "IGLOO_MCP_COMMUNITY_KEY": "mock-community-key",  # pragma: allowlist secret
            "IGLOO_MCP_APP_PASS": "mock-app-pass",  # pragma: allowlist secret
            "IGLOO_MCP_APP_ID": "mock-app-id",
            "IGLOO_MCP_USERNAME": "mock-username",
            "IGLOO_MCP_PASSWORD": "mock-password",  # pragma: allowlist secret
            "IGLOO_MCP_SERVER_NAME": "The Source",
            "IGLOO_MCP_SERVER_INSTRUCTIONS": "mock instructions",
            "GH_TOKEN": "must-not-leak",  # pragma: allowlist secret
            "ANTHROPIC_API_KEY": "must-not-leak",  # pragma: allowlist secret
            "TAVILY_API_KEY": "must-not-leak",  # pragma: allowlist secret
        }
    )

    result = run_in_process_group(
        ["bash", str(repo_root / "lima/run-the-source-mcp.sh")],
        env=env,
        cwd=repo_root,
        timeout=15,
    )

    assert result.returncode == 0, result.stderr

    def captured(path: Path) -> Capture:
        env_text, args_text = path.read_text().split("--ARGS--\n", maxsplit=1)
        child_env = dict(line.split("=", maxsplit=1) for line in env_text.splitlines())
        child_args = [line[1:-1] for line in args_text.splitlines()]
        return child_env, child_args

    return {name: captured(path) for name, path in capture_paths.items()}


@pytest.mark.unit
def test_the_source_wrapper_restricts_child_environment(
    repo_root: Path, isolated_env: dict[str, str], tmp_path: Path
):
    rustup_home = str(tmp_path / "rustup home")
    cargo_home = str(tmp_path / "cargo home")
    captures = _run_the_source_wrapper(
        repo_root,
        isolated_env,
        tmp_path,
        {"RUSTUP_HOME": rustup_home, "CARGO_HOME": cargo_home},
    )

    uv_env, uv_args = captures["uv"]
    assert set(uv_env) == {
        "HOME",
        "PATH",
        "SSL_CERT_FILE",
        "REQUESTS_CA_BUNDLE",
        "UV_CACHE_DIR",
        "UV_PROJECT_ENVIRONMENT",
        "RUSTUP_HOME",
        "CARGO_HOME",
        "PWD",
        "SHLVL",
        "_",
    }
    assert uv_env["RUSTUP_HOME"] == rustup_home
    assert uv_env["CARGO_HOME"] == cargo_home
    assert uv_args == [
        "sync",
        "--project",
        str(repo_root / "lima/the-source"),
        "--locked",
    ]

    mcp_env, mcp_args = captures["mcp"]
    assert set(mcp_env) == {
        "HOME",
        "PATH",
        "IGLOO_MCP_COMMUNITY",
        "IGLOO_MCP_COMMUNITY_KEY",
        "IGLOO_MCP_APP_PASS",
        "IGLOO_MCP_APP_ID",
        "IGLOO_MCP_USERNAME",
        "IGLOO_MCP_PASSWORD",
        "IGLOO_MCP_SERVER_NAME",
        "IGLOO_MCP_SERVER_INSTRUCTIONS",
        "SSL_CERT_FILE",
        "REQUESTS_CA_BUNDLE",
        "PWD",
        "SHLVL",
        "_",
    }
    assert mcp_env["IGLOO_MCP_PASSWORD"] == "mock-password"  # pragma: allowlist secret
    assert mcp_env["SSL_CERT_FILE"] == "/etc/ssl/certs/ca-certificates.crt"
    assert mcp_env["REQUESTS_CA_BUNDLE"] == "/etc/ssl/certs/ca-certificates.crt"
    assert mcp_args == []
    assert "ANTHROPIC_API_KEY" not in mcp_env
    assert "GH_TOKEN" not in mcp_env
    assert "RUSTUP_HOME" not in mcp_env
    assert "CARGO_HOME" not in mcp_env


@pytest.mark.unit
@pytest.mark.parametrize("forwarded", ["RUSTUP_HOME", "CARGO_HOME"])
def test_the_source_wrapper_forwards_each_toolchain_variable_independently(
    repo_root: Path,
    isolated_env: dict[str, str],
    tmp_path: Path,
    forwarded: str,
):
    omitted = "CARGO_HOME" if forwarded == "RUSTUP_HOME" else "RUSTUP_HOME"
    value = str(tmp_path / "toolchain home")
    env = {
        name: item
        for name, item in isolated_env.items()
        if name not in {"RUSTUP_HOME", "CARGO_HOME"}
    }

    captures = _run_the_source_wrapper(repo_root, env, tmp_path, {forwarded: value})

    uv_env, _ = captures["uv"]
    assert uv_env[forwarded] == value
    assert omitted not in uv_env


@pytest.mark.unit
@pytest.mark.parametrize(
    "toolchain_env",
    [
        pytest.param({}, id="unset"),
        pytest.param({"RUSTUP_HOME": "", "CARGO_HOME": ""}, id="empty"),
    ],
)
def test_the_source_wrapper_omits_unset_toolchain_environment(
    repo_root: Path,
    isolated_env: dict[str, str],
    tmp_path: Path,
    toolchain_env: dict[str, str],
):
    env = {
        name: value
        for name, value in isolated_env.items()
        if name not in {"RUSTUP_HOME", "CARGO_HOME"}
    }

    captures = _run_the_source_wrapper(repo_root, env, tmp_path, toolchain_env)

    uv_env, _ = captures["uv"]
    assert "RUSTUP_HOME" not in uv_env
    assert "CARGO_HOME" not in uv_env


@pytest.mark.unit
def test_the_source_lock_pins_the_full_dependency_graph(repo_root: Path):
    project = (repo_root / "lima/the-source/pyproject.toml").read_text()
    lock = (repo_root / "lima/the-source/uv.lock").read_text()
    commit = "69a24ab7c7a037e5faabda16f3a2da93c1fd4bcd"  # pragma: allowlist secret

    assert f'rev = "{commit}"' in project
    assert f"?rev={commit}#{commit}" in lock
    assert 'hash = "sha256:' in lock
    assert 'source = { registry = "https://pypi.org/simple" }' in lock


@pytest.mark.unit
def test_complete_enmaas_pair_does_not_generate_provider_or_model_config(
    repo_root: Path, isolated_env: dict[str, str]
):
    env = isolated_env | {
        "ANTHROPIC_API_KEY": "direct-anthropic-secret",  # pragma: allowlist secret
        "OPENAI_API_KEY": "direct-openai-secret",  # pragma: allowlist secret
        "ENMAAS_URL": "https://enmaas.example/v1",
        "ENMAAS_API_KEY": "gateway-secret",  # pragma: allowlist secret
    }

    config, serialized = _generated_config(repo_root, env)

    assert "providers" not in config
    assert "rits/zai-org/glm-5-3" not in serialized
    assert "{env:ENMAAS_URL}" not in serialized
    assert "{env:ENMAAS_API_KEY}" not in serialized
    assert all(
        value not in serialized
        for value in (
            "direct-anthropic-secret",
            "direct-openai-secret",
            "gateway-secret",
            "https://enmaas.example/v1",
        )
    )


@pytest.mark.unit
@pytest.mark.vm
def test_installed_vm_opencode_accepts_overlay_and_global_enmaas_config_schema(
    repo_root: Path, isolated_env: dict[str, str], tmp_path: Path
):
    """Run against the VM's pinned OpenCode, not the host-global config."""
    manifest = Path("/etc/devbox/tool-versions.json")
    opencode = shutil.which("opencode", path=isolated_env["PATH"])
    if not manifest.is_file() or opencode is None:
        pytest.skip("requires the provisioned Lima VM OpenCode installation")

    expected_version = json.loads(manifest.read_text())["tools"]["opencode"]["version"]
    # `isolated_env` is required here: the `host_credentials` fixture deliberately
    # poisons os.environ (including OPENCODE_CONFIG*), and inheriting it would
    # make the version probe fail for reasons unrelated to the pinned install.
    version_result = subprocess.run(
        [opencode, "--version"],
        check=False,
        capture_output=True,
        text=True,
        env=isolated_env,
    )
    assert version_result.returncode == 0, (
        f"`opencode --version` exited {version_result.returncode}:\n"
        f"stdout:\n{version_result.stdout}\nstderr:\n{version_result.stderr}"
    )
    version = version_result.stdout.strip()
    assert expected_version in version

    schema_env = isolated_env | {
        "CONTEXT7_API_KEY": "schema-context7-key",  # pragma: allowlist secret
        "TAVILY_API_KEY": "schema-tavily-key",  # pragma: allowlist secret
        "IGLOO_MCP_COMMUNITY": "schema-community",
        "IGLOO_MCP_COMMUNITY_KEY": "schema-community-key",  # pragma: allowlist secret
        "IGLOO_MCP_APP_PASS": "schema-app-pass",  # pragma: allowlist secret
        "IGLOO_MCP_APP_ID": "schema-app-id",
        "IGLOO_MCP_USERNAME": "schema-user",
        "IGLOO_MCP_PASSWORD": "schema-password",  # pragma: allowlist secret
        "ENMAAS_URL": "https://enmaas.example/v1",
        "ENMAAS_API_KEY": "schema-enmaas-key",  # pragma: allowlist secret
    }
    config, _ = _generated_config(repo_root, schema_env)
    # debug config is a schema/parser probe, not an MCP behavior test. Disable
    # configured servers so the CLI cannot start their external processes.
    for server_config in config["mcp"]["servers"].values():
        server_config["disabled"] = True
    home = tmp_path / "home"
    config_home = home / ".config"
    data_home = home / ".local/share"
    state_home = home / ".local/state"
    for path in (config_home, data_home, state_home):
        path.mkdir(parents=True)
    user_config_dir = config_home / "opencode"
    user_config_dir.mkdir()
    (user_config_dir / "opencode.jsonc").write_text(
        json.dumps(_user_global_enmaas_config())
    )
    env = {
        name: value
        for name, value in isolated_env.items()
        if name in {"PATH", "LANG", "LC_ALL", "TERM"}
    }
    env.update(
        {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(config_home),
            "XDG_DATA_HOME": str(data_home),
            "XDG_STATE_HOME": str(state_home),
            "ENMAAS_URL": schema_env["ENMAAS_URL"],
            "ENMAAS_API_KEY": schema_env["ENMAAS_API_KEY"],
            "OPENCODE_CONFIG_CONTENT": json.dumps(config),
            "OPENCODE_SERVER_PASSWORD": (
                "schema-test-password"  # pragma: allowlist secret
            ),
        }
    )

    state_dir = state_home / "opencode"
    state_dir.mkdir(parents=True)
    with socket.socket() as port_socket:
        port_socket.bind(("127.0.0.1", 0))
        port = port_socket.getsockname()[1]
    server = subprocess.Popen(
        [
            opencode,
            "serve",
            "--service",
            "--hostname",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if server.poll() is not None:
                stdout, stderr = server.communicate()
                pytest.fail(f"OpenCode schema server exited early:\n{stdout}\n{stderr}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("OpenCode schema server did not become ready")

        registration = state_dir / "service-local.json"
        registration.write_text(
            json.dumps(
                {
                    "version": expected_version,
                    "url": f"http://127.0.0.1:{port}",
                    "pid": server.pid,
                    "password": env["OPENCODE_SERVER_PASSWORD"],
                }
            )
        )
        result = run_in_process_group(
            [opencode, "debug", "config"], env=env, timeout=30
        )
    finally:
        if server.poll() is None:
            os.killpg(server.pid, signal.SIGTERM)
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(server.pid, signal.SIGKILL)
                server.wait(timeout=5)
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
    sources = json.loads(result.stdout)
    # OpenCode 2.x treats experimental.policies as deprecated and merges it into
    # top-level policies, so debug config reports the effective top-level form.
    generated = next(
        (
            source["info"]
            for source in sources
            if source.get("info", {}).get("policies")
        ),
        None,
    )
    assert generated is not None, "OpenCode omitted the generated runtime overlay"
    assert generated["policies"] == config["experimental"]["policies"]
    assert generated["mcp"]["servers"]["semble"]["command"] == ["semble"]
    assert set(generated["mcp"]["servers"]) == {
        "miro",
        "semble",
        "context7",
        "the-source",
    }
    # Every server is disabled before `debug config`; the accepted Miro entry
    # must keep its other fields unchanged.
    miro = generated["mcp"]["servers"]["miro"]
    assert miro["type"] == "remote"
    assert miro["url"] == "https://mcp.miro.com/"
    assert miro["oauth"] == {}
    assert miro["disabled"] is True
    assert "providers" not in generated
    assert "rits/zai-org/glm-5-3" not in json.dumps(generated)
    assert "github" not in generated["mcp"]["servers"]
    global_config = next(
        (
            source["info"]
            for source in sources
            if source.get("info", {})
            .get("providers", {})
            .get("openai", {})
            .get("models", {})
            .get("rits/zai-org/glm-5-3")
        ),
        None,
    )
    assert global_config is not None, "OpenCode omitted the user-managed config"
    providers = global_config["providers"]
    assert set(providers) == {"anthropic", "openai"}
    for provider in providers.values():
        assert provider["env"] == []
        assert set(provider["settings"]) == {"baseURL", "apiKey"}
    model = providers["openai"]["models"]["rits/zai-org/glm-5-3"]
    assert model["name"] == "GLM 5.3 (curvebender)"
    assert model["limit"] == {"context": 262000, "output": 128000}
    assert model["capabilities"] == {
        "tools": True,
        "input": ["text"],
        "output": ["text"],
    }
    assert {variant["id"] for variant in model["variants"]} == {
        "low",
        "high",
        "max",
    }
