"""Hold every writer of one directory to one mode.

Several roles create the same directory, ``~/.local/bin`` above all. When two of
them set different modes, every run changes it twice. The roles' task files are
read with ``helper_writer_scan``, so this covers the ``file`` tasks that
create a directory and give it a mode. A path the scan cannot resolve is
reported, and the ones known to exist are listed here.
"""

from __future__ import annotations

import collections
import tempfile
import textwrap
import typing as typ
from pathlib import Path, PurePosixPath

import pytest
from helper_writer_paths import is_unsettled
from helper_writer_scan import expand, loop_scopes, role_context
from helper_writer_strategies import (
    HOMES,
    MODE_PAIRS,
    NAMES,
    SECTIONS,
    SPELLINGS,
    UNSETTLED,
    spell,
)
from helper_writer_strategies import task as written_task
from hypothesis import given, settings
from hypothesis import strategies as st
from test_helper_writers import COLLECTIONS

UNRESOLVED: typ.Final[frozenset[tuple[str, str]]] = frozenset({
    # Temporary, installer or mount paths that are set while the play runs.
    ("agent_tools", "{{ agent_tools_codegraph_engine_staging_dir }}"),
    ("agent_tools", "{{ lody_mount_point }}"),
    ("agent_tools", "{{ lody_storage_parent }}"),
    ("agent_tools", "{{ lody_storage_root }}"),
    ("agent_tools", "{{ lody_storage_root }}/repos"),
    ("coderabbit_cli", "{{ coderabbit_cli_install.home_dir }}/.coderabbit"),
    ("rust_cleanup", "{{ rust_cleanup_config_path | dirname }}"),
    ("rust_glancer", "{{ rust_glancer_staging_dir }}/extracted"),
    ("user", "{{ item.home }}/.ssh"),
})


def scan_directories(
    root: Path,
) -> tuple[dict[str, set[tuple[str, str]]], set[tuple[str, str]]]:
    """Return the mode each role gives each directory, and the unresolved paths."""
    modes: dict[str, set[tuple[str, str]]] = collections.defaultdict(set)
    unresolved: set[tuple[str, str]] = set()
    for role in sorted(root.glob("*/roles/*")):
        tasks, variables = role_context(role)
        for task in tasks:
            arguments = task.get("ansible.builtin.file", task.get("file"))
            if not isinstance(arguments, dict):
                continue
            if arguments.get("state") != "directory" or "mode" not in arguments:
                continue
            written = str(arguments.get("path", arguments.get("dest", "")))
            for scope in loop_scopes(task, variables):
                path = expand(written, scope)
                if is_unsettled(path):
                    unresolved.add((role.name, written))
                else:
                    mode = expand(str(arguments["mode"]), scope)
                    # ``..`` is kept: PurePosixPath does not resolve it.
                    modes[str(PurePosixPath(path))].add((role.name, mode))
    return modes, unresolved


def _conflicts(
    modes: dict[str, set[tuple[str, str]]],
) -> dict[str, set[tuple[str, str]]]:
    """Return the directories whose writers do not agree on a mode."""
    return {
        path: writers
        for path, writers in modes.items()
        if len({mode for _, mode in writers}) > 1
    }


def _plant(root: Path, role: str, path: str, mode: str) -> None:
    """Write a role that creates ``path`` with ``mode`` under ``root``."""
    tasks = root / "planted/roles" / role / "tasks"
    tasks.mkdir(parents=True)
    (tasks / "main.yml").write_text(
        textwrap.dedent(
            f"""\
            - name: Group
              block:
                - name: Create the directory
                  ansible.builtin.file:
                    path: "{path}"
                    state: directory
                    mode: '{mode}'
            """
        ),
        encoding="utf-8",
    )


def test_a_planted_directory_conflict_is_found(tmp_path: Path) -> None:
    """Two spellings of one directory with two modes are reported.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    """
    _plant(tmp_path, "first", "{{ ansible_env.HOME }}/.local/bin", "0755")
    _plant(tmp_path, "second", "{{ ansible_facts['user_dir'] }}/.local/bin/", "0700")

    modes, _ = scan_directories(tmp_path)

    assert _conflicts(modes) == {
        "~/.local/bin": {("first", "0755"), ("second", "0700")}
    }, "the planted writer was missed"


@pytest.mark.parametrize(
    "path",
    [
        "{{ ansible_env.HOME }}/.local/./bin",
        "{{ ansible_env.HOME }}/.local//bin",
    ],
)
def test_equivalent_spellings_of_one_directory_are_compared(
    tmp_path: Path, path: str
) -> None:
    """A doubled separator or a ``.`` part names the same directory.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    path : str
        The second role's spelling.
    """
    _plant(tmp_path, "first", "{{ ansible_env.HOME }}/.local/bin", "0755")
    _plant(tmp_path, "second", path, "0700")

    modes, _ = scan_directories(tmp_path)

    assert _conflicts(modes) == {
        "~/.local/bin": {("first", "0755"), ("second", "0700")}
    }, "the second spelling was not compared"


@pytest.mark.parametrize(
    "path", ["{{ planted_unknown }}", "/home/{{ planted_unknown }}/bin"]
)
def test_an_unresolved_directory_is_reported(tmp_path: Path, path: str) -> None:
    """Nothing is skipped silently.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    path : str
        The planted path.
    """
    _plant(tmp_path, "planted", path, "0755")

    assert scan_directories(tmp_path)[1] == {("planted", path)}, (
        "an unresolved directory was skipped"
    )


_SCRATCH = """\
- name: Make a scratch directory
  ansible.builtin.tempfile:
    state: directory
  register: scratch
"""


def _plant_scratch(root: Path, role: str, *modes: str, registrations: int = 1) -> None:
    """Write a role that makes ``scratch`` and creates ``work`` under it."""
    tasks = root / "planted/roles" / role / "tasks"
    tasks.mkdir(parents=True)
    created = "".join(
        textwrap.dedent(
            f"""\
            - name: Create the work directory
              ansible.builtin.file:
                path: "{{{{ scratch.path }}}}/work"
                state: directory
                mode: '{mode}'
            """
        )
        for mode in modes
    )
    (tasks / "main.yml").write_text(_SCRATCH * registrations + created)


def test_temporary_directories_of_two_roles_are_not_one_path(tmp_path: Path) -> None:
    """One registered name in two roles is two allocations.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    """
    _plant_scratch(tmp_path, "first", "0700")
    _plant_scratch(tmp_path, "second", "0755")

    modes, unresolved = scan_directories(tmp_path)

    assert (len(modes), _conflicts(modes), unresolved) == (2, {}, set()), modes


def test_references_to_one_temporary_directory_match(tmp_path: Path) -> None:
    """Two modes for a directory under one allocation still conflict.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    """
    _plant_scratch(tmp_path, "planted", "0700", "0755")

    modes, _ = scan_directories(tmp_path)

    assert list(_conflicts(modes).values()) == [
        {("planted", "0700"), ("planted", "0755")}
    ], modes


def test_a_name_registered_twice_is_reported(tmp_path: Path) -> None:
    """The scan cannot tell which allocation a later reference means.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    """
    _plant_scratch(tmp_path, "planted", "0700", registrations=2)

    modes, unresolved = scan_directories(tmp_path)

    assert (dict(modes), unresolved) == (
        {},
        {("planted", "{{ scratch.path }}/work")},
    ), modes


def _plant_tasks(root: Path, role: str, tasks: str, defaults: str = "") -> None:
    """Write a role with ``tasks`` and ``defaults`` under ``root``."""
    for name, text in (("tasks", tasks), ("defaults", defaults)):
        path = root / "planted/roles" / role / name
        path.mkdir(parents=True)
        (path / "main.yml").write_text(text, encoding="utf-8")


def _create(path: str, mode: str, section: str, loop: str = "") -> str:
    """Return a task that creates the directory ``path`` with ``mode``."""
    arguments = {"path": path, "state": "directory", "mode": mode}
    return written_task("file", arguments, section, loop)


_DIRECTORY_SHAPE = st.tuples(
    st.sampled_from(SPELLINGS), st.sampled_from(SECTIONS), st.sampled_from(HOMES)
)


@settings(max_examples=60, deadline=None)
@given(
    name=st.sampled_from(NAMES),
    shapes=st.tuples(_DIRECTORY_SHAPE, _DIRECTORY_SHAPE),
    modes=MODE_PAIRS,
)
def test_two_modes_for_one_directory_always_conflict(
    name: str, shapes: tuple[tuple[str, str, str], ...], modes: list[str]
) -> None:
    """However two roles spell one directory, their modes are compared.

    Parameters
    ----------
    name : str
        The directory's last part.
    shapes : tuple[tuple[str, str, str], ...]
        Each role's spelling, task section and home directory spelling.
    modes : list[str]
        Two different modes.
    """
    with tempfile.TemporaryDirectory() as root:
        for role, (kind, section, home), mode in zip(
            ("first", "second"), shapes, modes, strict=True
        ):
            spelled = spell(kind, f"{home}/.local", name)
            written = _create(spelled.destination, mode, section, spelled.loop)
            _plant_tasks(Path(root), role, written, spelled.defaults)
        found, unresolved = scan_directories(Path(root))

    writers = {("first", modes[0]), ("second", modes[1])}
    assert _conflicts(found) == {f"~/.local/{name}": writers}, (
        f"{shapes} hid a conflict"
    )
    assert not unresolved, unresolved


@settings(max_examples=40, deadline=None)
@given(
    sections=st.tuples(st.sampled_from(SECTIONS), st.sampled_from(SECTIONS)),
    modes=MODE_PAIRS,
    shared=st.booleans(),
)
def test_a_temporary_directory_conflicts_only_with_itself(
    sections: tuple[str, str], modes: list[str], shared: bool
) -> None:
    """One role's allocation is one path; two roles' allocations are two.

    Parameters
    ----------
    sections : tuple[str, str]
        The task section of each creation.
    modes : list[str]
        Two different modes.
    shared : bool
        Whether one role makes both directories under its one allocation.
    """
    created = [
        _create("{{ scratch.path }}/work", mode, section)
        for mode, section in zip(modes, sections, strict=True)
    ]
    roles = (
        {"first": "".join(created)}
        if shared
        else dict(zip(("first", "second"), created, strict=True))
    )
    with tempfile.TemporaryDirectory() as root:
        for role, tasks in roles.items():
            _plant_tasks(Path(root), role, _SCRATCH + tasks)
        found, unresolved = scan_directories(Path(root))

    assert bool(_conflicts(found)) is shared, dict(found)
    assert not unresolved, unresolved


@settings(max_examples=60, deadline=None)
@given(
    name=st.sampled_from(NAMES),
    unsettled=st.sampled_from(UNSETTLED),
    section=st.sampled_from(SECTIONS),
)
def test_a_directory_that_is_not_settled_is_always_reported(
    name: str, unsettled: tuple[str, str], section: str
) -> None:
    """An unknown part is never skipped and never read as some other path.

    Parameters
    ----------
    name : str
        The last part of the path, where the form has one.
    unsettled : tuple[str, str]
        A path that cannot be settled and the defaults behind it.
    section : str
        The task section.
    """
    form, defaults = unsettled
    path = form.replace("%s", name)
    with tempfile.TemporaryDirectory() as root:
        _plant_tasks(Path(root), "planted", _create(path, "0755", section), defaults)
        found, unresolved = scan_directories(Path(root))

    assert unresolved == {("planted", path)}, path
    assert not found, dict(found)


def test_no_two_roles_give_a_directory_different_modes() -> None:
    """Every writer of one directory agrees on its mode."""
    modes, unresolved = scan_directories(COLLECTIONS)

    assert len({role for role, _ in modes["~/.local/bin"]}) > 1, (
        "the scan no longer sees the shared directory"
    )
    assert not _conflicts(modes), f"writers disagree: {_conflicts(modes)}"
    assert unresolved == UNRESOLVED, (
        "list each path the scan cannot resolve, or make it resolvable"
    )
