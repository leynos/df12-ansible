"""Shared diagnostics and deployment constants for the CodeGraph client.

The engine is a *system* unit running as its own UID, so the client no longer
derives the socket from ``XDG_RUNTIME_DIR`` and no longer trusts the caller's
own identity as proof of engine ownership. Every fixed name below is mirrored
in
``ansible/ansible_collections/df12/workstation/roles/agent_tools/vars/main.yml``;
a contract test keeps the two in step.
"""

from __future__ import annotations

import errno
import os
import typing as typ

if typ.TYPE_CHECKING:
    import pathlib

# System unit that owns the resident engine.
ENGINE_UNIT = "codegraph-engine.service"

# UID the engine runs as. inotify watches are charged per UID, so the client
# must prove the socket is owned by this identity and not by the caller.
ENGINE_USER = "codegraph"

# Group shared by the owner and the engine. It grants read access to the shared
# Lody storage and access to the engine's runtime directory.
ENGINE_GROUP = "lody"

# Fixed socket path. A runtime directory path is deliberately not derived from
# the caller's environment: a caller-controlled value would let an agent point
# the client at a socket it controls.
ENGINE_SOCKET = "/run/codegraph/cg-engine.sock"

# Root-owned directory holding the staged engine executable and the version
# marker the client checks. It lives outside every home, so the engine can run
# it while its mount namespace replaces the homes with an empty tmpfs.
ENGINE_INSTALL_DIR = "/opt/codegraph/bin"

# ``connect`` and ``lstat`` report this when the caller lacks the shared group
# that the engine's runtime directory and socket are restricted to. It is not
# proof on its own: SELinux and other LSMs report a denied file access with the
# same ``EACCES``, so ``_lacks_engine_group`` also confirms the process is
# outside the group before the message advises a new session.
_GROUP_NOT_MEMBER_ERRNOS = frozenset({errno.EACCES})
# ``SO_PEERPIDFD`` reports these on a kernel without process descriptors.
UNSUPPORTED_PIDFD_ERRNOS = frozenset({
    errno.EINVAL,
    errno.ENOPROTOOPT,
    errno.EOPNOTSUPP,
    errno.ENOSYS,
})

TRUE_VALUES = {"1", "true", "on", "yes"}
NO_CLIENT_MESSAGE = "No CodeGraph client was started."
CATEGORY_LAUNCHER_UNAVAILABLE = "[codegraph-mcp-launcher-unavailable]"
CATEGORY_INVALID_WORKSPACE = "[codegraph-mcp-invalid-workspace]"
CATEGORY_OUTSIDE_WORKTREE = "[codegraph-mcp-outside-worktree]"
CATEGORY_OUTSIDE_LODY_TREE = "[codegraph-mcp-outside-lody-tree]"
CATEGORY_WORKSPACE_UNREADABLE = "[codegraph-mcp-workspace-unreadable]"
CATEGORY_FORBIDDEN_ROOT = "[codegraph-mcp-forbidden-root]"
CATEGORY_UNSUPPORTED_ARGUMENT = "[codegraph-mcp-unsupported-argument]"
CATEGORY_UNSUPPORTED_ENGINE = "[codegraph-mcp-unsupported-engine]"
CATEGORY_ENGINE_MODE_REQUIRED = "[codegraph-mcp-engine-mode-required]"
CATEGORY_DAEMON_UNAVAILABLE = "[codegraph-mcp-daemon-unavailable]"
CATEGORY_SOCKET_UNVERIFIED = "[codegraph-mcp-socket-unverified]"
CATEGORY_ENGINE_OWNER = "[codegraph-mcp-engine-owner]"
CATEGORY_CONNECTION_LOST = "[codegraph-mcp-connection-lost]"
BROKEN_PIPE_MESSAGE = "stdout closed while relaying MCP bytes"


class LauncherError(Exception):
    """A bounded launcher failure with a stable diagnostic category."""

    def __init__(self, category: str, message: str) -> None:
        """Build a diagnostic by joining its stable category and detail.

        Parameters
        ----------
        category : str
            Stable bracketed launcher diagnostic category, kept as
            ``category`` so telemetry can count it without parsing the text.
        message : str
            Actionable explanation for the rejected launch.
        """
        super().__init__(f"{category} {message}")
        self.category = category


def _fail_before_connection(category: str, message: str) -> LauncherError:
    """Build a rejection message that makes the no-start guarantee explicit.

    Returns
    -------
    LauncherError
        Error with a stable category and the no-client-started statement.
    """
    return LauncherError(category, f"{message} {NO_CLIENT_MESSAGE}")


def _lacks_engine_group(error: OSError, group_gid: int) -> bool:
    """Return whether *error* is a refusal this session's own groups explain.

    ``EACCES`` does not identify its cause: SELinux and other LSMs report a
    denied file access, including ``search`` and ``connectto``, with the same
    errno a missing group produces. Only the process's group list separates
    them, so a session that already holds *group_gid* keeps the generic
    diagnostic rather than advice a new session cannot satisfy.

    Parameters
    ----------
    error : OSError
        The refusal raised while inspecting or connecting to the socket.
    group_gid : int
        Resolved GID of the shared group.

    Returns
    -------
    bool
        True when the refusal is ``EACCES`` and this session is outside
        *group_gid*, which is the one case a new session can fix.
    """
    if error.errno not in _GROUP_NOT_MEMBER_ERRNOS:
        return False
    return group_gid != os.getegid() and group_gid not in os.getgroups()


def _group_access_error(path: pathlib.Path, error: OSError) -> LauncherError:
    """Explain a socket refused for want of the shared group.

    The socket is group-accessible only, so a refusal almost always means this
    session started before the role added the account to the shared group:
    supplementary groups are fixed at login, so the fix is a new session, not a
    retry.

    Call it only once :func:`_lacks_engine_group` has confirmed the session is
    really outside the group, or the remedy is offered to a policy denial.

    Returns
    -------
    LauncherError
        The unavailable-daemon diagnostic naming the group and the remedy.
    """
    return _fail_before_connection(
        CATEGORY_DAEMON_UNAVAILABLE,
        f"permission denied connecting to {str(path)!r} ({error.strerror}); this "
        f"session is not a member of group {ENGINE_GROUP!r}. Group membership is "
        "fixed when a session starts, so start a new login session or agent "
        "session after the role adds the account to that group.",
    )
