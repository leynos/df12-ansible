"""Refusal paths that keep the managed client on the dedicated engine.

The resident engine runs as its own UID so its inotify watches are charged to
that account rather than to the agents'. These tests drive the installed
launcher as a process and pin every refusal that keeps the client from undoing
that split: a socket or unit owned by another user, a session that has not yet
gained the shared group, and a workspace the engine could not read. Each
refusal must leave no client running and no upstream launcher executed.

Denials the test process cannot provoke -- a policy denial the session's own
groups do not explain, a genuinely group-less session, a peer under another UID
and a caller's hostile environment -- are specified in-process by
:mod:`test_codegraph_launcher_modules`.

Run with::

    uv run pytest tests/test_codegraph_launcher_admission.py
"""

from __future__ import annotations

import grp
import os
import pathlib
import pwd
import shutil

import pytest
from codegraph_launcher_engine_utils import (
    LauncherRunOverrides,
    configure_engine,
    create_git_repository,
    start_stand_in_engine,
    stop_stand_in_engine,
)
from codegraph_launcher_test_utils import (
    ENGINE_ATTACH_EVENT,
    LauncherHarness,
    LauncherInvocation,
    create_launcher_harness,
    lody_workspace_path,
    read_engine_events,
    run_launcher,
)

CATEGORY_ENGINE_OWNER = "[codegraph-mcp-engine-owner]"
CATEGORY_DAEMON_UNAVAILABLE = "[codegraph-mcp-daemon-unavailable]"
CATEGORY_OUTSIDE_LODY_TREE = "[codegraph-mcp-outside-lody-tree]"
CATEGORY_WORKSPACE_UNREADABLE = "[codegraph-mcp-workspace-unreadable]"
CATEGORY_UNSUPPORTED_ENGINE = "[codegraph-mcp-unsupported-engine]"
NO_CLIENT = "No CodeGraph client was started."


def _other_user() -> str:
    """Return an existing account other than the one running the tests."""
    name = next(
        (entry.pw_name for entry in pwd.getpwall() if entry.pw_uid != os.getuid()),
        None,
    )
    if name is None:
        pytest.skip("the host has no second account to stand in for the engine")
    return name


def _other_group(excluded_gid: int) -> str:
    """Return an existing group other than *excluded_gid*."""
    name = next(
        (entry.gr_name for entry in grp.getgrall() if entry.gr_gid != excluded_gid),
        None,
    )
    if name is None:
        pytest.skip("the host has no second group to stand in for the shared group")
    return name


def _supplementary_group(excluded_gid: int) -> str:
    """Return a member group other than *excluded_gid* the account may chgrp to."""
    names: list[str] = []
    for gid in os.getgroups():
        if gid == excluded_gid:
            continue
        try:
            names.append(grp.getgrgid(gid).gr_name)
        except KeyError:
            continue
    if not names:
        pytest.skip("the test account has no supplementary group to chgrp to")
    return names[0]


def _set_installed_constant(harness: LauncherHarness, name: str, value: str) -> None:
    """Rewrite one fixed value in the harness's installed launcher copy."""
    common = harness.launcher_path.parent / "codegraph_mcp" / "common.py"
    lines = common.read_text(encoding="utf-8").splitlines(keepends=True)
    prefix = f"{name} = "
    matches = [index for index, line in enumerate(lines) if line.startswith(prefix)]
    assert len(matches) == 1, f"the launcher copy must declare {name} exactly once"
    lines[matches[0]] = f"{prefix}{value!r}\n"
    common.write_text("".join(lines), encoding="utf-8")


def _refusal(harness: LauncherHarness, cwd: pathlib.Path) -> str:
    """Run the launcher, require a clean refusal, and return its stderr."""
    result = run_launcher(harness, LauncherInvocation(cwd=cwd))
    stderr = result.stderr.decode("utf-8", errors="replace")
    assert result.returncode != 0, stderr
    assert NO_CLIENT in stderr, stderr
    assert result.stdout == b"", result.stdout
    assert not harness.tripwire_log.exists(), (
        "a refused client must not execute an upstream launcher"
    )
    return stderr


def _attached(harness: LauncherHarness) -> bool:
    """Return whether any client attached to the stand-in engine."""
    return any(
        event["event"] == ENGINE_ATTACH_EVENT for event in read_engine_events(harness)
    )


def test_socket_owned_by_another_user_is_refused(tmp_path: pathlib.Path) -> None:
    """An engine running under any account but the engine user is refused.

    The fixture engine runs as the test user. Naming another account as the
    engine user makes that socket, and its directory, belong to "the wrong
    user", which is exactly what an engine the relay auto-spawned as the owner
    would look like.
    """
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    _set_installed_constant(harness, "ENGINE_USER", _other_user())
    engine = start_stand_in_engine(harness)
    try:
        configure_engine(harness, engine)
        stderr = _refusal(harness, repository)
        assert CATEGORY_ENGINE_OWNER in stderr, stderr
        assert not _attached(harness), "a foreign-owned socket must not be used"
    finally:
        stop_stand_in_engine(engine)


def test_unit_declaring_another_user_is_refused(tmp_path: pathlib.Path) -> None:
    """A unit whose ``User=`` was changed is refused even if the peer matches."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    engine = start_stand_in_engine(harness)
    try:
        configure_engine(harness, engine, LauncherRunOverrides(user="someone-else"))
        stderr = _refusal(harness, repository)
        assert CATEGORY_ENGINE_OWNER in stderr, stderr
        assert "User='someone-else'" in stderr, stderr
        assert not _attached(harness), "a unit on another UID must not be used"
    finally:
        stop_stand_in_engine(engine)


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses socket permissions")
def test_denial_at_the_socket_lstat_despite_the_group_keeps_the_generic_diagnostic(
    tmp_path: pathlib.Path,
) -> None:
    """``EACCES`` on the socket's ``lstat`` is not always a missing group.

    ``/run/codegraph`` is ``0750`` and group ``lody``, so a session outside the
    group can stat the directory but not the socket inside it. This test's
    session holds the group the launcher resolves, exactly as an enforcing
    host's operator does, and still meets ``EACCES`` because the directory was
    stripped of search permission. SELinux produces the same errno for a
    denied ``search``, so the launcher must confirm the session is outside the
    group before offering a new one, and keep the plain error here. The case
    where the session really lacks the group is driven end-to-end by the
    Molecule scenario's ``--clear-groups`` launch and in-process by
    :mod:`test_codegraph_launcher_modules`.
    """
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    engine = start_stand_in_engine(harness)
    try:
        configure_engine(harness, engine)
        harness.runtime.chmod(0)
        stderr = _refusal(harness, repository)
        assert CATEGORY_DAEMON_UNAVAILABLE in stderr, stderr
        assert "is not a member of group" not in stderr, (
            "this session holds the group, so a new session cannot be the remedy"
        )
        assert "Permission denied" in stderr, stderr
    finally:
        harness.runtime.chmod(0o750)
        stop_stand_in_engine(engine)


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses socket permissions")
def test_denial_at_connect_despite_the_group_keeps_the_generic_diagnostic(
    tmp_path: pathlib.Path,
) -> None:
    """``EACCES`` on ``connect`` is not always a missing group.

    Supplementary groups are fixed at login, so a session started before the
    role added the account to ``lody`` fails until it is replaced. SELinux
    reports a denied ``connectto`` with the same errno, however, and a new
    session changes nothing under a policy denial. This session holds the group
    and still meets ``EACCES`` because every permission was removed from the
    socket, so the launcher must keep the plain error and the unit to check.
    """
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    engine = start_stand_in_engine(harness)
    try:
        configure_engine(harness, engine)
        harness.socket.chmod(0)
        stderr = _refusal(harness, repository)
        assert CATEGORY_DAEMON_UNAVAILABLE in stderr, stderr
        assert "is not a member of group" not in stderr, (
            "this session holds the group, so a new session cannot be the remedy"
        )
        assert "Permission denied" in stderr, stderr
    finally:
        harness.socket.chmod(0o770)
        stop_stand_in_engine(engine)


def test_worktree_outside_the_lody_tree_is_rejected(tmp_path: pathlib.Path) -> None:
    """A worktree outside the shared storage root is refused before connecting.

    Accepting an arbitrary project would widen the engine's read grant
    silently, so the launcher refuses it rather than index what it cannot read.
    """
    harness = create_launcher_harness(tmp_path / "fixture")
    outside = create_git_repository(tmp_path / "project tree")
    managed = lody_workspace_path(harness, "workspace")
    stderr = _refusal(harness, outside)
    assert CATEGORY_OUTSIDE_LODY_TREE in stderr, stderr
    assert str(outside.resolve()) in stderr, stderr
    assert not managed.exists(), "a refusal must not create the managed tree"


def test_symlinked_repository_anchor_cannot_expose_private_owner_files(
    tmp_path: pathlib.Path,
) -> None:
    """Resolve a linked `repos` anchor before admitting any workspace."""
    harness = create_launcher_harness(tmp_path / "fixture")
    private = harness.home / "private source"
    repository = create_git_repository(private / "workspace")
    lody_root = harness.home / ".lody"
    lody_root.mkdir()
    (lody_root / "repos").symlink_to(private, target_is_directory=True)

    stderr = _refusal(harness, lody_root / "repos" / "workspace")

    assert CATEGORY_OUTSIDE_LODY_TREE in stderr, stderr
    assert str(repository.resolve()) in stderr, stderr


def test_worktree_without_group_read_is_rejected(tmp_path: pathlib.Path) -> None:
    """A root the shared group cannot read and search is refused."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    repository.chmod(0o700)
    stderr = _refusal(harness, repository)
    assert CATEGORY_WORKSPACE_UNREADABLE in stderr, stderr
    assert "drwx------" in stderr, stderr


def test_private_catalogue_without_running_repo_bind_is_refused(
    tmp_path: pathlib.Path,
) -> None:
    """An old engine namespace cannot traverse a newly private catalogue."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    catalogue = harness.home / ".lody"
    catalogue.chmod(0o700)
    (catalogue / "repos").chmod(0o750)
    repository.chmod(0o750)
    engine = start_stand_in_engine(harness)
    try:
        configure_engine(harness, engine)
        stderr = _refusal(harness, repository)
        assert CATEGORY_WORKSPACE_UNREADABLE in stderr, stderr
        assert str(catalogue) in stderr, stderr
        assert not _attached(harness), "a refused workspace must not be attached"
    finally:
        stop_stand_in_engine(engine)


def test_project_directory_without_group_search_is_rejected(
    tmp_path: pathlib.Path,
) -> None:
    """A workspace root whose parent the engine cannot traverse is refused.

    The root alone can carry group read while the project directory above it
    does not, when that directory's ACL mask was tightened after the migration.
    The engine would then index an empty tree, so the launcher checks every
    directory between the storage root and the workspace root.
    """
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(
        lody_workspace_path(harness, "project/workspace")
    )
    repository.parent.chmod(0o700)
    stderr = _refusal(harness, repository)
    assert CATEGORY_WORKSPACE_UNREADABLE in stderr, stderr
    assert str(repository.parent) in stderr, stderr
    assert "drwx------" in stderr, stderr


def test_project_directory_with_a_foreign_group_is_rejected(
    tmp_path: pathlib.Path,
) -> None:
    """Group search on an ancestor is not enough without the shared group.

    A directory moved in from elsewhere can keep a foreign group and still
    carry mode 0750. Its group bits then belong to that other group, and the
    engine's shared group falls through to the empty "other" bits, so the
    launcher refuses the ancestor rather than let the engine index an empty
    tree.
    """
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(
        lody_workspace_path(harness, "project/workspace")
    )
    project = repository.parent
    project.chmod(0o750)
    shutil.chown(project, group=_supplementary_group(os.getgid()))
    stderr = _refusal(harness, repository)
    assert CATEGORY_WORKSPACE_UNREADABLE in stderr, stderr
    assert str(project) in stderr, stderr
    assert "drwxr-x---" in stderr, stderr


def test_worktree_outside_the_shared_group_is_rejected(tmp_path: pathlib.Path) -> None:
    """A root that does not carry the shared group is refused.

    The storage root's setgid bit gives every new entry the shared group, so
    a root without it was created before the migration or moved in from
    elsewhere, and the engine would read it only by accident of its mode.
    """
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    _set_installed_constant(
        harness, "ENGINE_GROUP", _other_group(repository.stat().st_gid)
    )
    stderr = _refusal(harness, repository)
    assert CATEGORY_WORKSPACE_UNREADABLE in stderr, stderr


def test_unknown_engine_version_is_rejected(tmp_path: pathlib.Path) -> None:
    """A package update cannot silently change the private attach contract."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    marker = harness.install_dir / ".engine-version"
    marker.write_text("0.22.0\n", encoding="ascii")
    stderr = _refusal(harness, repository)
    assert CATEGORY_UNSUPPORTED_ENGINE in stderr, stderr
    assert str(marker) in stderr, stderr
