"""Ask the production launcher whether it admits a built storage tree.

The property tests generate trees and compare admission against a model. They
do not own the mechanics of reaching the production rule: importing the
role's unsubstituted module, standing in a shared group, and reading a refusal
out of the launcher's own error class. That machinery lives here so the test
module states what the rule must say, and this module states how it is asked.
"""

import grp
import importlib
import os
import pathlib
import sys
import tempfile
import types
import typing as typ

import pytest
from conftest import REPO_ROOT

LAUNCHER_FILES = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools/files"
)
CATEGORY_WORKSPACE_UNREADABLE = "[codegraph-mcp-workspace-unreadable]"


class Launcher(typ.NamedTuple):
    """The loaded production module and the error class it raises."""

    lody_tree: types.ModuleType
    error_type: type[BaseException]


class BuiltTree(typ.NamedTuple):
    """A real tree created from one generated case."""

    storage_root: pathlib.Path
    root: pathlib.Path
    traversed: tuple[pathlib.Path, ...]


def load_launcher() -> Launcher:
    """Import the launcher's unsubstituted module from the role's files tree.

    Returns
    -------
    Launcher
        The production decision module and the launcher's own error class.
    """
    for cached in [key for key in sys.modules if key.startswith("codegraph_mcp")]:
        del sys.modules[cached]
    sys.path.insert(0, str(LAUNCHER_FILES))
    try:
        lody_tree = importlib.import_module("codegraph_mcp.lody_tree")
        common = importlib.import_module("codegraph_mcp.common")
    finally:
        sys.path.remove(str(LAUNCHER_FILES))
    return Launcher(lody_tree=lody_tree, error_type=common.LauncherError)


def shared_group() -> tuple[int, str]:
    """Return a supplementary group this process can move a directory into.

    A directory cannot be moved between groups without root, so a process
    holding no supplementary group has no way to model the engine's shared
    group and the test skips rather than asserting on an arrangement it could
    not build. Holding an identifier is not the same as being able to use it:
    a container's supplementary gid can be an overflow id with no ``/etc/group``
    entry, and an unmapped one cannot be applied at all. The candidate is
    therefore applied to a scratch directory before it is offered, so the skip
    covers every way the arrangement cannot be built rather than only the
    process holding no group at all.

    Returns
    -------
    tuple[int, str]
        The group's identifier and name; it stands in for the engine's group.
    """
    held = [gid for gid in os.getgroups() if gid != os.getegid()]
    if not held:
        pytest.skip("this process holds no supplementary group to model")
    gid = held[0]
    try:
        name = grp.getgrgid(gid).gr_name
    except KeyError:
        pytest.skip(f"supplementary gid {gid} has no group name to model")
    try:
        with tempfile.TemporaryDirectory() as scratch:
            os.chown(scratch, -1, gid)
    except OSError as error:
        pytest.skip(f"supplementary gid {gid} cannot be applied here: {error}")
    return gid, name


def refusal(
    launcher: Launcher,
    tree: BuiltTree,
    shared_name: str,
    monkeypatch: pytest.MonkeyPatch,
) -> str | None:
    """Return the rule's refusal of *tree*'s root, or ``None`` when admitted.

    Returns
    -------
    str | None
        The refusal's whole diagnostic, or ``None`` when the root was admitted.
    """
    monkeypatch.setattr(
        launcher.lody_tree, "_lody_storage_root", lambda: tree.storage_root
    )
    monkeypatch.setattr(launcher.lody_tree, "ENGINE_GROUP", shared_name)
    message: str | None = None
    try:
        launcher.lody_tree._require_engine_readable(tree.root)
    except launcher.error_type as error:
        message = str(error)
    if message is not None:
        assert (  # ruff: ignore[assert] - test helper assertion
            CATEGORY_WORKSPACE_UNREADABLE in message
        ), message
    return message


def admits(
    launcher: Launcher,
    tree: BuiltTree,
    shared_name: str,
    monkeypatch: pytest.MonkeyPatch,
) -> bool:
    """Return whether the production rule admits *tree*'s root.

    Returns
    -------
    bool
        True when no refusal was raised.
    """
    return refusal(launcher, tree, shared_name, monkeypatch) is None
