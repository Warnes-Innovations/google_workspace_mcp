"""Resolution of the per-user data directory and its contents.

Kept free of other project imports so ``auth`` and ``core`` can both use it.

Precedence for every location is the specific variable, then
``WORKSPACE_MCP_DIR`` (the root), then the default ``~/.google_workspace_mcp``.
"""

import os
import socket
from typing import Optional

ROOT_ENV = "WORKSPACE_MCP_DIR"
CREDENTIALS_ENV = "WORKSPACE_MCP_CREDENTIALS_DIR"
LEGACY_CREDENTIALS_ENV = "GOOGLE_MCP_CREDENTIALS_DIR"
LOG_ENV = "WORKSPACE_MCP_LOG_DIR"
SOCKET_ENV = "WORKSPACE_MCP_SOCKET"

DEFAULT_ROOT_NAME = ".google_workspace_mcp"


def _env_path(name: str) -> Optional[str]:
    value = os.getenv(name)
    return os.path.expanduser(value) if value else None


def get_data_root() -> Optional[str]:
    """Return the data root, or None when no home directory can be resolved."""
    configured = _env_path(ROOT_ENV)
    if configured:
        # Absolute, so a later chdir cannot move where credentials are read.
        return os.path.abspath(configured)
    home_dir = os.path.expanduser("~")
    if home_dir and home_dir != "~":
        return os.path.join(home_dir, DEFAULT_ROOT_NAME)
    return None


def get_credentials_dir() -> str:
    """Directory holding stored credentials and OAuth state."""
    for name in (CREDENTIALS_ENV, LEGACY_CREDENTIALS_ENV):
        explicit = _env_path(name)
        if explicit:
            return explicit
    root = get_data_root()
    if root:
        return os.path.join(root, "credentials")
    return os.path.join(os.getcwd(), ".credentials")


def credentials_dir_source() -> tuple[str, bool]:
    """Name the variable that selects the credentials directory.

    Returns ``(variable_name, is_set)``; the preferred name is returned when
    nothing is set.
    """
    for name in (CREDENTIALS_ENV, LEGACY_CREDENTIALS_ENV, ROOT_ENV):
        if os.getenv(name):
            return name, True
    return CREDENTIALS_ENV, False


def get_log_dir() -> str:
    """Directory used for file logging."""
    explicit = _env_path(LOG_ENV)
    if explicit:
        return explicit
    root = get_data_root()
    if root:
        return os.path.join(root, "logs")
    return os.path.join(os.getcwd(), "logs")


def get_default_socket_path() -> str:
    """Per-user, per-host socket path inside the data root.

    The host name is part of the file name because a home directory may be
    shared (for example over NFS) between hosts, and a Unix socket is only
    reachable from the host that created it.
    """
    root = get_data_root()
    if not root:
        raise RuntimeError(
            "Cannot place the Unix socket: no home directory is available. "
            f"Set {SOCKET_ENV} or {ROOT_ENV}."
        )
    host = socket.gethostname().split(".")[0] or "localhost"
    return os.path.join(root, f"{host}.sock")


def get_socket_path() -> Optional[str]:
    """Socket path requested through ``WORKSPACE_MCP_SOCKET``, if any."""
    return _env_path(SOCKET_ENV)
