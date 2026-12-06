import os
import socket
import stat

import pytest

from core import paths
from core.unix_socket import UnixSocketError, bind_private_unix_socket, remove_socket


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (
        paths.ROOT_ENV,
        paths.CREDENTIALS_ENV,
        paths.LEGACY_CREDENTIALS_ENV,
        paths.LOG_ENV,
        paths.SOCKET_ENV,
    ):
        monkeypatch.delenv(name, raising=False)


def test_defaults_without_env(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / ".google_workspace_mcp"
    assert paths.get_credentials_dir() == str(root / "credentials")
    assert paths.get_log_dir() == str(root / "logs")
    host = socket.gethostname().split(".")[0]
    assert paths.get_default_socket_path() == str(root / f"{host}.sock")


def test_root_variable_moves_everything(monkeypatch, tmp_path):
    monkeypatch.setenv(paths.ROOT_ENV, str(tmp_path / "data"))
    assert paths.get_credentials_dir() == str(tmp_path / "data" / "credentials")
    assert paths.get_log_dir() == str(tmp_path / "data" / "logs")
    assert paths.get_default_socket_path().startswith(str(tmp_path / "data"))


def test_specific_variables_beat_root(monkeypatch, tmp_path):
    monkeypatch.setenv(paths.ROOT_ENV, str(tmp_path / "data"))
    monkeypatch.setenv(paths.LEGACY_CREDENTIALS_ENV, str(tmp_path / "legacy"))
    assert paths.get_credentials_dir() == str(tmp_path / "legacy")
    monkeypatch.setenv(paths.CREDENTIALS_ENV, str(tmp_path / "creds"))
    assert paths.get_credentials_dir() == str(tmp_path / "creds")
    monkeypatch.setenv(paths.LOG_ENV, str(tmp_path / "logs"))
    assert paths.get_log_dir() == str(tmp_path / "logs")


def test_credentials_source_reports_root(monkeypatch, tmp_path):
    assert paths.credentials_dir_source() == (paths.CREDENTIALS_ENV, False)
    monkeypatch.setenv(paths.ROOT_ENV, str(tmp_path))
    assert paths.credentials_dir_source() == (paths.ROOT_ENV, True)


def test_all_credential_resolvers_agree(monkeypatch, tmp_path):
    from auth.credential_store import LocalDirectoryCredentialStore
    from auth.google_auth import get_default_credentials_dir
    from auth.oauth21_session_store import _get_default_oauth_state_file

    monkeypatch.setenv(paths.ROOT_ENV, str(tmp_path))
    expected = str(tmp_path / "credentials")
    assert get_default_credentials_dir() == expected
    assert LocalDirectoryCredentialStore().base_dir == expected
    assert _get_default_oauth_state_file() == os.path.join(
        expected, "oauth_states.json"
    )


def test_socket_is_private_from_creation(tmp_path):
    path = str(tmp_path / "s.sock")
    sock = bind_private_unix_socket(path)
    try:
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        client = socket.socket(socket.AF_UNIX)
        client.connect(path)
        client.close()
    finally:
        sock.close()
        remove_socket(path)
    assert not os.path.exists(path)


def test_stale_socket_is_replaced_but_live_one_is_not(tmp_path):
    path = str(tmp_path / "s.sock")
    stale = bind_private_unix_socket(path)
    stale.close()  # file remains, nothing listens
    live = bind_private_unix_socket(path)
    try:
        with pytest.raises(UnixSocketError, match="already listening"):
            bind_private_unix_socket(path)
    finally:
        live.close()
        remove_socket(path)


def test_refuses_to_replace_a_regular_file(tmp_path):
    path = tmp_path / "s.sock"
    path.write_text("data")
    with pytest.raises(UnixSocketError, match="not a socket"):
        bind_private_unix_socket(str(path))
    assert path.read_text() == "data"


def test_rejects_overlong_path(tmp_path):
    with pytest.raises(UnixSocketError, match="longer than"):
        bind_private_unix_socket(str(tmp_path / ("x" * 120) / "s.sock"))


def test_rejects_group_writable_parent(tmp_path):
    parent = tmp_path / "shared"
    parent.mkdir()
    parent.chmod(0o775)
    with pytest.raises(UnixSocketError, match="chmod go-rwx"):
        bind_private_unix_socket(str(parent / "s.sock"))


def test_remove_socket_spares_a_replacement(tmp_path):
    from core.unix_socket import socket_identity

    path = str(tmp_path / "s.sock")
    first = bind_private_unix_socket(path)
    identity = socket_identity(path)
    first.close()
    os.unlink(path)
    second = bind_private_unix_socket(path)
    try:
        remove_socket(path, identity)
        assert os.path.exists(path)
    finally:
        second.close()
        remove_socket(path)


def _args(unix_socket, transport):
    import argparse

    return argparse.Namespace(unix_socket=unix_socket, transport=transport)


def test_env_socket_is_ignored_for_stdio_but_flag_is_an_error(monkeypatch, tmp_path):
    import main

    monkeypatch.setenv(paths.SOCKET_ENV, str(tmp_path / "s.sock"))
    assert main.resolve_unix_socket_path(_args(None, "stdio")) is None
    with pytest.raises(SystemExit):
        main.resolve_unix_socket_path(_args("", "stdio"))
    assert main.resolve_unix_socket_path(_args(None, "streamable-http")) == str(
        tmp_path / "s.sock"
    )


def test_server_removes_socket_on_sigterm(tmp_path):
    import subprocess
    import sys
    import time
    from pathlib import Path

    root = tmp_path / "data"
    root.mkdir(mode=0o700)
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "WORKSPACE_MCP_DIR": str(root),
        "GOOGLE_OAUTH_CLIENT_ID": "id",
        "GOOGLE_OAUTH_CLIENT_SECRET": "secret",
        "WORKSPACE_MCP_SOCKET": str(root / "s.sock"),
    }
    repo = Path(__file__).resolve().parents[2]
    proc = subprocess.Popen(
        [
            sys.executable,
            "main.py",
            "--transport",
            "streamable-http",
            "--single-user",
            "--tools",
            "drive",
        ],
        cwd=repo,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    sock_path = root / "s.sock"
    try:
        deadline = time.time() + 60
        while time.time() < deadline and not sock_path.exists():
            assert proc.poll() is None, "server exited before binding"
            time.sleep(0.2)
        assert sock_path.exists()
        time.sleep(1)  # let uvicorn install its signal handling
        proc.terminate()
        proc.wait(timeout=20)
    finally:
        proc.kill()
    assert not sock_path.exists()


def test_relative_root_is_made_absolute(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(paths.ROOT_ENV, "rel")
    assert paths.get_data_root() == str(tmp_path / "rel")


def test_credentials_dir_check_creates_private_directory(tmp_path):
    from core.utils import check_credentials_directory_permissions

    old = os.umask(0o022)
    try:
        target = tmp_path / "a" / "b"
        check_credentials_directory_permissions(str(target))
    finally:
        os.umask(old)
    assert (target.stat().st_mode & 0o777) == 0o700


def test_socket_mode_callback_listener_is_guarded(monkeypatch):
    from unittest.mock import AsyncMock, patch

    from fastapi.testclient import TestClient

    from auth.oauth_callback_server import MinimalOAuthServer
    from core.attachment_storage import CALLBACK_TOKEN_ENV

    monkeypatch.setenv("MCP_SINGLE_USER_MODE", "1")
    with patch("core.attachment_storage.get_attachment_storage") as storage:
        client = TestClient(MinimalOAuthServer().app)

    with (
        patch(
            "auth.oauth_callback_server.handle_auth_callback",
            new=AsyncMock(return_value=("u@example.com", object())),
        ) as handler,
        patch("auth.oauth_callback_server.check_client_secrets", return_value=None),
    ):
        monkeypatch.delenv(CALLBACK_TOKEN_ENV, raising=False)
        client.get("/oauth2callback?code=c")
        assert handler.call_args.kwargs["allow_missing_state_fallback"] is True

        monkeypatch.setenv(CALLBACK_TOKEN_ENV, "secret")
        client.get("/oauth2callback?code=c")
        assert handler.call_args.kwargs["allow_missing_state_fallback"] is False

    storage.return_value.get_attachment_metadata.return_value = None
    monkeypatch.setenv(CALLBACK_TOKEN_ENV, "secret")
    assert client.get("/attachments/x").status_code == 404
    assert client.get("/attachments/x?t=wrong").status_code == 404
    storage.return_value.get_attachment_metadata.assert_not_called()
    client.get("/attachments/x?t=secret")
    storage.return_value.get_attachment_metadata.assert_called_once()


def test_socket_mode_port_range_is_wide_and_high():
    from auth.port_resolver import (
        SOCKET_MODE_FALLBACK_COUNT,
        SOCKET_MODE_PREFERRED_PORT,
    )

    assert SOCKET_MODE_PREFERRED_PORT >= 10000
    assert SOCKET_MODE_PREFERRED_PORT + SOCKET_MODE_FALLBACK_COUNT < 32768
    assert SOCKET_MODE_FALLBACK_COUNT >= 50
