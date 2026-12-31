"""Managed buildlimits user units must not request mount or kernel namespacing.

The admission role installs every unit below ``~/.config/systemd/user`` and so
runs it in the owner's *user* manager. systemd.exec(5) (systemd 257, the Rocky
10 release) says that file-system namespacing is not available to user
services on its own: the options listed below either implicitly enable
``PrivateUsers=`` there or do not work without it. When systemd does
add the implicit user namespace, it maps only the owner's uid, so root-owned
ancestors such as ``/`` and ``/home`` appear as ``nobody`` (uid 65534). The
archiver's path-trust check accepts a path component only when its owner is the
user or root, so it refused the state directory and reported ``unreadable``.
``PrivateTmp=yes`` caused exactly that on the outcome archive.

The set is closed on purpose. A future unit that genuinely needs one of these
options must be a system unit, or this test must be amended with a
justification and a behavioural test that runs the unit for real.
"""

from __future__ import annotations

import pytest
from test_buildlimits_unit_contract import TEMPLATES, Unit, render

# Options that make a per-user manager add a private user namespace: those
# systemd.exec(5) tags "in which case PrivateUsers= is implicitly enabled", and
# those that systemd 257 lists in exec_context_need_unprivileged_private_users()
# (src/core/exec-invoke.c).
IMPLICIT_PRIVATE_USERS = frozenset({
    "RootDirectory",
    "RootImage",
    "ExtensionDirectories",
    "ProtectHome",
    "ReadWritePaths",
    "ReadOnlyPaths",
    "InaccessiblePaths",
    "ExecPaths",
    "NoExecPaths",
    "TemporaryFileSystem",
    "PrivateTmp",
    "PrivateDevices",
    "PrivateNetwork",
    "NetworkNamespacePath",
    "PrivateIPC",
    "IPCNamespacePath",
    "PrivateMounts",
    "MountFlags",
    "ProtectHostname",
    "ProtectClock",
    "ProtectKernelTunables",
    "ProtectKernelModules",
    "ProtectKernelLogs",
    "PrivateUsers",
    "PrivatePIDs",
    "ProtectSystem",
    "ProtectControlGroups",
    "MountAPIVFS",
    "BindPaths",
    "BindReadOnlyPaths",
    "BindLogSockets",
})

# Options that need mount or user namespacing but are in neither list; the man
# page states that this class is "not available" in user services without
# PrivateUsers=true, so they would be inert or need a forbidden option.
UNAVAILABLE_WITHOUT_USER_NAMESPACE = frozenset({
    "ProtectProc",
    "ProcSubset",
    "MountImages",
    "ExtensionImages",
    "DelegateNamespaces",
})

# Supervisor, cache, archive service and timer, and the slice.
MINIMUM_TEMPLATES = 5

FORBIDDEN = IMPLICIT_PRIVATE_USERS | UNAVAILABLE_WITHOUT_USER_NAMESPACE

USER_UNIT_TEMPLATES = sorted(
    path.name
    for pattern in ("*.service.j2", "*.timer.j2", "*.slice.j2")
    for path in TEMPLATES.glob(pattern)
)


def test_the_user_unit_templates_are_discovered() -> None:
    """The glob finds the archive unit, so the parametrized checks are not vacuous."""
    assert "buildlimits-outcome-archive.service.j2" in USER_UNIT_TEMPLATES, (
        f"the archive service template is missing from {USER_UNIT_TEMPLATES}"
    )
    assert len(USER_UNIT_TEMPLATES) >= MINIMUM_TEMPLATES, (
        f"expected at least {MINIMUM_TEMPLATES} user unit templates"
    )


def namespacing_directives(unit: Unit) -> list[str]:
    """List the directives of a parsed unit that need a user namespace."""
    return sorted(
        f"[{section}] {key}"
        for section, directives in unit.items()
        for key in directives
        if key in FORBIDDEN
    )


@pytest.mark.parametrize(
    "key",
    [
        "PrivateTmp",
        "ProtectSystem",
        "BindPaths",
        "BindReadOnlyPaths",
        "BindLogSockets",
        "PrivateUsers",
    ],
)
def test_a_namespacing_option_is_reported(key: str) -> None:
    """The guard reports each option that would unshare a user namespace."""
    unit: Unit = {"Service": {key: ["yes"], "NoNewPrivileges": ["yes"]}}

    assert namespacing_directives(unit) == [f"[Service] {key}"], (
        f"{key}= must be refused in a user unit"
    )


@pytest.mark.parametrize("template", USER_UNIT_TEMPLATES)
def test_no_user_unit_requests_namespacing(template: str) -> None:
    """A managed user unit sets no option that needs a user namespace."""
    offending = namespacing_directives(render(template))

    assert not offending, (
        f"{template} runs in the owner's user manager, where {offending} "
        "would unshare a user namespace that maps root-owned ancestors to "
        "uid 65534; remove them or make this a system unit"
    )
