"""Property tests for the launcher's rule on what the engine may read.

``lody_tree`` refuses a workspace root the dedicated engine could not read: the
root itself, and every directory between it and the bound repository root, must
name the engine's shared group and carry the group bits the engine needs. Those
checks decide whether a launch registers a tree the engine would index as
empty, so they are stated here as one model over generated trees rather than as
a handful of hand-built layouts.

Each generated tree is created under a real temporary directory, because
``stat`` is the input the rules read. The shared group is a supplementary group
this process already holds, so a directory can be brought into or out of that
group without root. Admission is then compared against an independent model:
the root is admitted exactly when it names the shared group and carries group
read and search, and every directory between the repository root and the root
names the shared group and carries group search.

The rule is about the grant the role provisions, not what the kernel would
happen to permit. A root reachable through the "other" bits is still refused,
because the engine is meant to read it through the shared group only.

Run with::

    uv run pytest tests/test_codegraph_launcher_lody_tree_properties.py
"""

from __future__ import annotations

import os
import pathlib
import stat
import tempfile
import typing as typ
from types import SimpleNamespace

import pytest
from codegraph_launcher_probe import (
    BuiltTree,
    Launcher,
    admits,
    load_launcher,
    refusal,
    shared_group,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

READ_SEARCH = stat.S_IRGRP | stat.S_IXGRP
# Modes spanning the combinations the rule distinguishes: group read and
# search, only one of them, neither, and modes that grant the same access to
# "other" so the rule cannot be satisfied by falling through to it. The owner
# keeps its own search bit in every mode, so the tree stays removable and the
# test process can still read the metadata beneath a directory the engine
# cannot enter.
MODES = st.sampled_from([0o750, 0o755, 0o700, 0o710, 0o705, 0o777])
# Each generated segment becomes one directory below ``repos``, so the
# shallowest tree still traverses ``repos``; the deepest has four ancestors.
SEGMENTS = st.lists(
    st.text(
        alphabet="abcdefghijklmnopqrstuvwxyz0123456789-_",
        min_size=1,
        max_size=8,
    ),
    min_size=1,
    max_size=4,
    unique=True,
)


class DirectoryState(typ.NamedTuple):
    """The two facts the rule reads from one directory's metadata."""

    mode: int
    is_shared_group: bool


class TreeCase(typ.NamedTuple):
    """One generated storage tree and the states applied to it."""

    segments: list[str]
    ancestor_states: list[DirectoryState]
    root_state: DirectoryState


@pytest.fixture(name="launcher", scope="module")
def launcher_fixture() -> Launcher:
    """Return the loaded launcher for the module's whole run."""
    return load_launcher()


def _directories(segments: list[str]) -> tuple[pathlib.Path, ...]:
    """Return the traversed directories, nearest the storage root first.

    Parameters
    ----------
    segments : list[str]
        The workspace root's path components below ``repos``.

    Returns
    -------
    tuple[pathlib.Path, ...]
        The ``repos`` anchor and each intermediate directory, in the
        order the production rule walks them.
    """
    return (
        pathlib.Path(".lody") / "repos",
        *(
            (pathlib.Path(".lody") / "repos").joinpath(*segments[:depth])
            for depth in range(1, len(segments))
        ),
    )


def _state() -> st.SearchStrategy[DirectoryState]:
    """Return a strategy for any state a directory could be found in.

    Returns
    -------
    st.SearchStrategy[DirectoryState]
        A mode from :data:`MODES` and either the shared group or the owner's.
    """
    return st.builds(DirectoryState, mode=MODES, is_shared_group=st.booleans())


def _unreadable_ancestor() -> st.SearchStrategy[DirectoryState]:
    """Return a strategy for an ancestor the engine could not search.

    Each drawn state keeps the owner's own search bit, so the test process can
    still read the metadata below it. That is what lets a refusal name the
    broken directory: a directory the owner itself cannot traverse is refused
    by the "cannot confirm" branch instead, which is a different contract.

    Returns
    -------
    st.SearchStrategy[DirectoryState]
        A state missing group search, or naming a group other than the shared
        one even though its bits would otherwise do.
    """
    return st.one_of(
        st.builds(
            DirectoryState,
            mode=st.just(0o700),
            is_shared_group=st.just(True),
        ),
        st.builds(
            DirectoryState,
            mode=st.sampled_from([0o750, 0o755]),
            is_shared_group=st.just(False),
        ),
    )


@st.composite
def trees(draw: st.DrawFn) -> TreeCase:
    """Draw a tree with one state per traversed directory and one for the root.

    Returns
    -------
    TreeCase
        The generated tree.
    """
    segments = draw(SEGMENTS)
    count = len(_directories(segments))
    return TreeCase(
        segments=segments,
        ancestor_states=draw(st.lists(_state(), min_size=count, max_size=count)),
        root_state=draw(_state()),
    )


@st.composite
def trees_with_one_bad_ancestor(draw: st.DrawFn) -> tuple[TreeCase, int]:
    """Draw an otherwise readable tree with exactly one ancestor made unsearchable.

    Returns
    -------
    tuple[TreeCase, int]
        The tree and the index of the ancestor that was broken.
    """
    segments = draw(SEGMENTS)
    states = [DirectoryState(0o750, is_shared_group=True)] * len(_directories(segments))
    index = draw(st.integers(min_value=0, max_value=len(states) - 1))
    states[index] = draw(_unreadable_ancestor())
    return (
        TreeCase(
            segments=segments,
            ancestor_states=states,
            root_state=DirectoryState(0o750, is_shared_group=True),
        ),
        index,
    )


def _set_state(directory: pathlib.Path, state: DirectoryState, shared_gid: int) -> None:
    """Apply one generated state to a real directory."""
    directory.chmod(state.mode)
    os.chown(directory, -1, shared_gid if state.is_shared_group else os.getegid())


def _build_tree(case: TreeCase, base: pathlib.Path, shared_gid: int) -> BuiltTree:
    """Create the generated tree and apply each directory's state.

    Hypothesis calls the test body more than once per pytest item, so each
    case gets a directory of its own rather than reusing *base*. States are
    applied deepest first: removing an ancestor's search bit would otherwise
    stop the test process from reaching the directories below it. For the same
    reason every generated mode keeps the owner's search bit: pytest removes
    the whole temporary tree afterwards, with the owner's own credentials.

    Parameters
    ----------
    case : TreeCase
        The generated segments and states.
    base : pathlib.Path
        Temporary directory the case's storage root is created under.
    shared_gid : int
        Group identifier standing in for the engine's shared group.

    Returns
    -------
    BuiltTree
        The storage root, the workspace root and every traversed directory.
    """
    case_root = pathlib.Path(tempfile.mkdtemp(dir=base, prefix="case-"))
    storage_root = case_root / ".lody"
    root = (storage_root / "repos").joinpath(*case.segments)
    root.mkdir(parents=True)
    traversed = tuple(case_root / relative for relative in _directories(case.segments))
    assert len(traversed) == len(case.ancestor_states), (
        "the generated states must line up with the directories they describe"
    )
    _set_state(root, case.root_state, shared_gid)
    for directory, state in zip(
        reversed(traversed), reversed(case.ancestor_states), strict=True
    ):
        _set_state(directory, state, shared_gid)
    storage_root.chmod(0o700)
    return BuiltTree(storage_root=storage_root, root=root, traversed=traversed)


def _admits_by_model(case: TreeCase) -> bool:
    """Return the invariant's own answer for one generated tree.

    Returns
    -------
    bool
        Whether the modelled rule admits the root.
    """
    root_ok = case.root_state.is_shared_group and (
        case.root_state.mode & READ_SEARCH == READ_SEARCH
    )
    ancestors_ok = all(
        state.is_shared_group and state.mode & stat.S_IXGRP == stat.S_IXGRP
        for state in case.ancestor_states
    )
    return root_ok and ancestors_ok


@settings(
    max_examples=60,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(case=trees())
def test_admission_is_the_group_and_mode_rule_at_every_depth(
    tmp_path: pathlib.Path,
    launcher: Launcher,
    monkeypatch: pytest.MonkeyPatch,
    case: TreeCase,
) -> None:
    """Admission is exactly the group-and-mode rule, at every generated depth.

    The generated tree varies its depth, each directory's mode, and which
    directory names the shared group. A rule that skipped the storage root or
    ``repos``, read the wrong group bits, or accepted the root on the strength
    of its "other" bits would disagree with the model here.
    """
    shared_gid, shared_name = shared_group()
    tree = _build_tree(case, tmp_path, shared_gid)

    admitted = admits(launcher, tree, shared_name, monkeypatch)

    assert admitted is _admits_by_model(case), case


@settings(
    max_examples=40,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(case_and_index=trees_with_one_bad_ancestor())
def test_a_single_unsearchable_ancestor_is_refused_and_named(
    tmp_path: pathlib.Path,
    launcher: Launcher,
    monkeypatch: pytest.MonkeyPatch,
    case_and_index: tuple[TreeCase, int],
) -> None:
    """One unsearchable ancestor refuses the root and the diagnostic names it.

    The position matters: ``repos`` and every intermediate directory
    are traversed, so a check that skipped one would still refuse while
    leaving an operator looking at the wrong directory. Repairing the one
    broken directory must then admit the root, which attributes the refusal to
    it alone rather than to an unrelated defect in the generated tree.
    """
    case, index = case_and_index
    shared_gid, shared_name = shared_group()
    tree = _build_tree(case, tmp_path, shared_gid)
    broken = tree.traversed[index]

    message = refusal(launcher, tree, shared_name, monkeypatch)
    assert message is not None, (
        "an ancestor the engine cannot search must refuse the workspace root"
    )
    assert str(broken) in message, (
        "the refusal must name the directory the engine cannot search"
    )

    _set_state(broken, DirectoryState(0o750, is_shared_group=True), shared_gid)
    assert admits(launcher, tree, shared_name, monkeypatch), (
        "repairing the only unsearchable ancestor must restore admission"
    )


def test_private_catalogue_root_still_admits_shared_repo(
    tmp_path: pathlib.Path,
    launcher: Launcher,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A catalogue chmod must not hide a shared repository from the engine."""
    shared_gid = os.getegid()
    shared_name = "fixture-shared"
    monkeypatch.setattr(
        launcher.lody_tree.grp,
        "getgrnam",
        lambda _name: SimpleNamespace(gr_gid=shared_gid),
    )
    case = TreeCase(
        segments=["project", "worktrees", "session"],
        ancestor_states=[
            DirectoryState(0o2750, is_shared_group=True),
            DirectoryState(0o2750, is_shared_group=True),
            DirectoryState(0o2750, is_shared_group=True),
        ],
        root_state=DirectoryState(0o2750, is_shared_group=True),
    )
    tree = _build_tree(case, tmp_path, shared_gid)

    assert tree.storage_root.stat().st_mode & 0o7777 == 0o700, (
        "the catalogue parent must remain private in the admission case"
    )
    assert admits(launcher, tree, shared_name, monkeypatch), (
        "the engine bind exposes only repos; the catalogue parent is private"
    )
