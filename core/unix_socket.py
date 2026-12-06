"""Create a Unix domain socket that only its owner can connect to."""

import os
import socket
import stat
import sys
from typing import Optional

# sun_path is 108 bytes on Linux and 104 on macOS, including the terminator.
_MAX_PATH_BYTES = 103


class UnixSocketError(RuntimeError):
    """The socket could not be created safely."""


def _check_parent(parent: str) -> None:
    try:
        st = os.stat(parent)
    except FileNotFoundError:
        os.makedirs(parent, mode=0o700)
        return
    if not stat.S_ISDIR(st.st_mode):
        raise UnixSocketError(f"{parent} is not a directory")
    if st.st_uid != os.geteuid():
        raise UnixSocketError(f"{parent} is not owned by the current user")
    # Linux enforces connect() through the socket file's own mode. Other
    # platforms may ignore it, so there the directory must keep others out.
    forbidden = 0o022 if sys.platform.startswith("linux") else 0o077
    if st.st_mode & forbidden:
        raise UnixSocketError(
            f"{parent} has mode {oct(stat.S_IMODE(st.st_mode))}; "
            f"run: chmod go-rwx {parent}"
        )


def _remove_stale(path: str) -> None:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.geteuid():
        raise UnixSocketError(f"{path} exists and is not a socket owned by you")
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(0.5)
        probe.connect(path)
    except (ConnectionRefusedError, FileNotFoundError):
        os.unlink(path)
        return
    except OSError as exc:
        raise UnixSocketError(f"cannot tell whether {path} is in use: {exc}")
    finally:
        probe.close()
    raise UnixSocketError(f"another server is already listening on {path}")


def bind_private_unix_socket(path: str) -> socket.socket:
    """Bind and listen on ``path`` with mode 0600 from the moment it exists.

    The mode is set through the umask rather than a later chmod, and uvicorn's
    own ``uds`` option is avoided because it creates the socket as 0666.
    """
    path = os.path.abspath(path)
    if len(os.fsencode(path)) > _MAX_PATH_BYTES:
        raise UnixSocketError(
            f"socket path is longer than {_MAX_PATH_BYTES} bytes: {path}. "
            "Set WORKSPACE_MCP_SOCKET to a shorter path."
        )
    _check_parent(os.path.dirname(path))
    _remove_stale(path)

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old_umask = os.umask(0o177)
    try:
        sock.bind(path)
    except OSError:
        sock.close()
        raise
    finally:
        os.umask(old_umask)

    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode != 0o600:
        sock.close()
        os.unlink(path)
        raise UnixSocketError(f"{path} was created with mode {oct(mode)}, not 0600")
    sock.listen(128)
    return sock


def socket_identity(path: str) -> tuple[int, int]:
    """Return (device, inode) of the socket file at ``path``."""
    st = os.stat(path)
    return st.st_dev, st.st_ino


def remove_socket(path: str, identity: Optional[tuple[int, int]] = None) -> None:
    """Remove the socket file if it is still ours.

    Pass the ``identity`` taken at bind time so a socket re-created at the same
    path by another instance is never removed by this one.
    """
    try:
        st = os.lstat(path)
        if identity is not None and (st.st_dev, st.st_ino) != identity:
            return
        if stat.S_ISSOCK(st.st_mode) and st.st_uid == os.geteuid():
            os.unlink(path)
    except FileNotFoundError:
        pass
