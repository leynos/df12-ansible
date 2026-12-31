"""Tests for the scenario-owned fixture directory vector module.

Every test works below ``tmp_path`` and observes the result with independent
``os`` calls rather than the module's own report. Ownership is driven through a
scripted account database and a recording ``chown``, because an unprivileged
test cannot change ownership for real.

Run with::

    uv run pytest tests/test_codegraph_fixture_directories.py
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses as dc
import grp
import os
import pwd
import re
import stat
import types
import typing as typ
from pathlib import Path

import pytest
from codegraph_fixture_staging_support import fail, load_module, run

MODULE = "codegraph_fixture_directories"


@pytest.fixture(name="directories")
def directories_fixture() -> types.ModuleType:
    """Return a freshly loaded copy of the module."""
    return load_module(MODULE)


def _entry(path: Path, mode: str = "0755", **extra: str) -> dict[str, str]:
    """Return one manifest or directory entry with *overrides* applied."""
    return {"path": str(path), "mode": mode, **extra}


def _mode(path: Path) -> int:
    """Return the permission bits of *path*, not following links."""
    return stat.S_IMODE(os.lstat(path).st_mode)


@pytest.fixture
def umask() -> cabc.Iterator[None]:
    """Run under a restrictive umask so the explicit mode is what is observed."""
    previous = os.umask(0o077)
    try:
        yield
    finally:
        os.umask(previous)


@pytest.mark.usefixtures("umask")
def test_creates_parents_before_children_with_exact_modes(
    directories: types.ModuleType, tmp_path: Path
) -> None:
    """A vector of nested directories is created with its modes, in one call."""
    root, child = tmp_path / "a", tmp_path / "a" / "b"
    payload = run(
        directories,
        {"directories": [_entry(root, "0755"), _entry(child, "0700")]},
    )
    assert payload["changed"] is True, (
        "A vector of nested directories is created with its modes, in one call"
    )
    assert [r["path"] for r in typ.cast("list[dict]", payload["results"])] == [
        str(root),
        str(child),
    ], "A vector of nested directories is created with its modes, in one call"
    assert (_mode(root), _mode(child)) == (0o755, 0o700), (
        "A vector of nested directories is created with its modes, in one call"
    )


@pytest.mark.usefixtures("umask")
def test_repeat_run_reports_no_change(
    directories: types.ModuleType, tmp_path: Path
) -> None:
    """Correct existing state is a no-op."""
    args = {"directories": [_entry(tmp_path / "a", "0750")]}
    run(directories, args)
    again = run(directories, args)
    assert again["changed"] is False, "Correct existing state is a no-op"
    assert again["results"] == [
        {"path": str(tmp_path / "a"), "changed": False, "actions": []}
    ], "Correct existing state is a no-op"


def test_corrects_a_wrong_mode_only(
    directories: types.ModuleType, tmp_path: Path
) -> None:
    """An existing directory with another mode is changed, nothing else."""
    target = tmp_path / "a"
    target.mkdir()
    target.chmod(0o777)
    payload = run(directories, {"directories": [_entry(target, "0755")]})
    assert payload["results"] == [
        {"path": str(target), "changed": True, "actions": ["mode"]}
    ], "An existing directory with another mode is changed, nothing else"
    assert _mode(target) == 0o755, (
        "An existing directory with another mode is changed, nothing else"
    )


def test_check_mode_plans_without_changing(
    directories: types.ModuleType, tmp_path: Path
) -> None:
    """Check mode reports the plan and leaves the filesystem alone."""
    target = tmp_path / "a"
    payload = run(directories, {"directories": [_entry(target)]}, check_mode=True)
    assert payload["changed"] is True, (
        "Check mode reports the plan and leaves the filesystem alone"
    )
    assert payload["check_mode"] is True, (
        "Check mode reports the plan and leaves the filesystem alone"
    )
    assert not target.exists(), (
        "Check mode reports the plan and leaves the filesystem alone"
    )


@dc.dataclass(slots=True)
class _Ownership:
    """Record the ownership changes the module attempted."""

    chowns: list[tuple[str, int, int]]


@pytest.fixture(name="ownership")
def ownership_fixture(
    directories: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> _Ownership:
    """Script an account database and record every ``chown``."""
    me, group = os.getuid(), os.getgid()
    monkeypatch.setattr(
        pwd,
        "getpwnam",
        lambda name: types.SimpleNamespace(pw_uid=me + 1 if name == "other" else me),
    )
    monkeypatch.setattr(
        grp,
        "getgrnam",
        lambda name: types.SimpleNamespace(
            gr_gid=group + 1 if name == "other" else group
        ),
    )
    record = _Ownership(chowns=[])
    monkeypatch.setattr(
        os, "chown", lambda path, uid, gid: record.chowns.append((str(path), uid, gid))
    )
    return record


def test_owner_and_group_are_applied_when_different(
    directories: types.ModuleType, tmp_path: Path, ownership: _Ownership
) -> None:
    """A differing owner and group are reported and applied once each."""
    target = tmp_path / "a"
    payload = run(
        directories,
        {"directories": [_entry(target, owner="other", group="other")]},
    )
    results = typ.cast("list[dict]", payload["results"])
    assert results[0]["actions"] == ["created"], (
        "A differing owner and group are reported and applied once each"
    )
    assert [c[0] for c in ownership.chowns] == [str(target)], (
        "A differing owner and group are reported and applied once each"
    )
    assert ownership.chowns[0][1:] == (os.getuid() + 1, os.getgid() + 1), (
        "A differing owner and group are reported and applied once each"
    )


def test_matching_owner_and_group_are_a_no_op(
    directories: types.ModuleType, tmp_path: Path, ownership: _Ownership
) -> None:
    """An already-correct owner and group cause no chown and no change."""
    target = tmp_path / "a"
    target.mkdir()
    target.chmod(0o755)
    payload = run(
        directories, {"directories": [_entry(target, owner="me", group="me")]}
    )
    assert payload["changed"] is False, (
        "An already-correct owner and group cause no chown and no change"
    )
    assert ownership.chowns == [], (
        "An already-correct owner and group cause no chown and no change"
    )


def test_wrong_owner_on_existing_directory_is_planned(
    directories: types.ModuleType, tmp_path: Path, ownership: _Ownership
) -> None:
    """A differing owner on an existing directory is an ``owner`` action."""
    target = tmp_path / "a"
    target.mkdir()
    target.chmod(0o755)
    payload = run(
        directories,
        {"directories": [_entry(target, owner="other")]},
        check_mode=True,
    )
    assert payload["results"] == [
        {"path": str(target), "changed": True, "actions": ["owner"]}
    ], "A differing owner on an existing directory is an ``owner`` action"
    assert ownership.chowns == [], (
        "A differing owner on an existing directory is an ``owner`` action"
    )


def test_unknown_account_fails_before_any_change(
    directories: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An account that does not exist is refused with nothing created."""

    def missing(name: str) -> typ.NoReturn:
        """Fail like an account lookup that finds nothing."""
        raise KeyError(name)

    monkeypatch.setattr(pwd, "getpwnam", missing)
    payload = fail(
        directories,
        {
            "directories": [
                _entry(tmp_path / "first"),
                _entry(tmp_path / "second", owner="ghost"),
            ]
        },
    )
    assert "unknown account" in str(payload["msg"]), (
        "An account that does not exist is refused with nothing created"
    )
    assert not (tmp_path / "first").exists(), (
        "An account that does not exist is refused with nothing created"
    )


@pytest.mark.parametrize(
    ("make", "expected"),
    [
        pytest.param(lambda tp: [], "non-empty list", id="empty"),
        pytest.param(lambda tp: None, "unable to convert to list", id="not-a-list"),
        pytest.param(lambda tp: ["x"], "unable to convert to dict", id="not-a-mapping"),
        pytest.param(lambda tp: [{"path": str(tp)}], "keys must include", id="no-mode"),
        pytest.param(
            lambda tp: [{"path": str(tp), "mode": "0755", "x": 1}],
            "keys must include",
            id="extra-key",
        ),
        pytest.param(
            lambda tp: [_entry(Path("relative"))], "absolute path", id="relative"
        ),
        pytest.param(
            lambda tp: [{"path": f"{tp}/a/../b", "mode": "0755"}],
            "normalised",
            id="dotdot",
        ),
        pytest.param(lambda tp: [_entry(tp, "rwx")], "octal string", id="bad-mode"),
        pytest.param(lambda tp: [_entry(tp, "99")], "octal string", id="short-mode"),
        pytest.param(
            lambda tp: [_entry(tp, owner="a b")], "account name", id="bad-owner"
        ),
        pytest.param(
            lambda tp: [_entry(tp / "a"), _entry(tp / "a")],
            "already used at directories",
            id="repeat",
        ),
    ],
)
def test_malformed_requests_change_nothing(
    directories: types.ModuleType,
    tmp_path: Path,
    make: cabc.Callable[[Path], object],
    expected: str,
) -> None:
    """Every malformed vector fails before any directory exists."""
    payload = fail(directories, {"directories": make(tmp_path)})
    assert re.search(expected, str(payload["msg"])), (
        "Every malformed vector fails before any directory exists"
    )
    assert sorted(tmp_path.iterdir()) == [], (
        "Every malformed vector fails before any directory exists"
    )


def test_unlisted_missing_parent_is_refused(
    directories: types.ModuleType, tmp_path: Path
) -> None:
    """A child whose parent is neither present nor listed is a failure."""
    payload = fail(
        directories, {"directories": [_entry(tmp_path / "missing" / "child")]}
    )
    assert "not listed earlier" in str(payload["msg"]), (
        "A child whose parent is neither present nor listed is a failure"
    )
    assert not (tmp_path / "missing").exists(), (
        "A child whose parent is neither present nor listed is a failure"
    )


def test_child_listed_before_parent_is_refused(
    directories: types.ModuleType, tmp_path: Path
) -> None:
    """Order matters: a child ahead of its parent is not planned."""
    payload = fail(
        directories,
        {"directories": [_entry(tmp_path / "a" / "b"), _entry(tmp_path / "a")]},
    )
    assert "not listed earlier" in str(payload["msg"]), (
        "Order matters: a child ahead of its parent is not planned"
    )
    assert not (tmp_path / "a").exists(), (
        "Order matters: a child ahead of its parent is not planned"
    )


def test_file_in_the_way_conflicts_without_changing_earlier_entries(
    directories: types.ModuleType, tmp_path: Path
) -> None:
    """A regular file where a directory belongs aborts the whole vector."""
    (tmp_path / "blocked").write_text("x", encoding="utf-8")
    payload = fail(
        directories,
        {"directories": [_entry(tmp_path / "first"), _entry(tmp_path / "blocked")]},
    )
    assert "non-directory" in str(payload["msg"]), (
        "A regular file where a directory belongs aborts the whole vector"
    )
    assert not (tmp_path / "first").exists(), (
        "A regular file where a directory belongs aborts the whole vector"
    )


def test_symbolic_link_conflicts(directories: types.ModuleType, tmp_path: Path) -> None:
    """A link to a directory is not silently followed or replaced."""
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    payload = fail(directories, {"directories": [_entry(tmp_path / "link")]})
    assert "symbolic link" in str(payload["msg"]), (
        "A link to a directory is not silently followed or replaced"
    )


def test_filesystem_failure_reports_completed_work(
    directories: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure part-way reports the directories already made."""
    real_mkdir = os.mkdir
    second = tmp_path / "second"

    def flaky(path: str | os.PathLike[str], *args: int) -> None:
        """Fail creating the second directory, as a full disk would."""
        if Path(path) == second:
            raise PermissionError(13, "denied", str(path))
        real_mkdir(path, *args)

    monkeypatch.setattr(os, "mkdir", flaky)
    payload = fail(
        directories,
        {"directories": [_entry(tmp_path / "first"), _entry(second)]},
    )
    assert "failed after 1 of 2 directories" in str(payload["msg"]), (
        "A failure part-way reports the directories already made"
    )
    results = typ.cast("list[dict[str, object]]", payload["results"])
    assert [(r["path"], r["actions"]) for r in results] == [
        (str(tmp_path / "first"), ["created"])
    ], "A failure part-way reports the directories already made"
    assert (tmp_path / "first").is_dir(), (
        "A failure part-way reports the directories already made"
    )
