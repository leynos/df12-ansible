"""Hold every writer of one ``~/.local/bin`` name to one mode.

The roles' task files are read by ``helper_writer_scan``, so this reaches
writers that the order test in ``test_shared_path_modes.py`` does not execute.
A destination that the scan cannot resolve is reported, and the ones known to
exist are listed here.
"""

from __future__ import annotations

import tempfile
import textwrap
import typing as typ
from pathlib import Path

import pytest
from helper_writer_scan import scan
from helper_writer_strategies import (
    HOMES,
    MODE_PAIRS,
    NAMES,
    SECTIONS,
    SPELLINGS,
    UNSETTLED,
    spell,
    task,
)
from hypothesis import given, settings
from hypothesis import strategies as st

REPO_ROOT = Path(__file__).resolve().parents[1]
COLLECTIONS = REPO_ROOT / "ansible/ansible_collections/df12"
UNRESOLVED: typ.Final[frozenset[tuple[str, str]]] = frozenset({
    # Names come from the agent-helper-scripts manifest, which the role checks.
    ("agent_tools", "{{ ansible_env.HOME }}/.local/bin/{{ item.name }}"),
    # Set while the play runs; the CodeGraph engine lives under its own prefix.
    ("agent_tools", "{{ agent_tools_codegraph_engine_executable }}"),
    ("coderabbit_cli", "{{ coderabbit_cli_install.home_dir }}/.coderabbit/auth.json"),
    ("rust_glancer", "{{ rust_glancer_archive }}"),
    ("rust_glancer", "{{ rust_glancer_staging_dir }}/extracted"),
    ("system", "{{ system_psi_source.path }}"),
    # The names are whatever the uv release archive holds.
    ("uv_tools", "{{ uv_tools_uv_path | dirname }}"),
})


def _plant(root: Path, role: str, tasks: str, defaults: str = "") -> None:
    """Write a role with ``tasks`` and ``defaults`` under ``root``."""
    path = root / "planted/roles" / role
    for name, text in (("tasks", tasks), ("defaults", defaults)):
        (path / name).mkdir(parents=True, exist_ok=True)
        (path / name / "main.yml").write_text(textwrap.dedent(text), encoding="utf-8")


WRITER = """\
- name: Write tool
  ansible.builtin.copy:
    src: tool
    dest: "{{ ansible_env.HOME }}/.local/bin/tool"
    mode: '0700'
"""


@pytest.mark.parametrize(
    ("tasks", "defaults"),
    [
        pytest.param(
            f"""\
            - name: Group
              {section}:
                - name: Write tool
                  ansible.builtin.copy:
                    src: tool
                    dest: "{{{{ ansible_env.HOME }}}}/.local/bin/tool"
                    mode: '0755'
            """,
            "",
            id=section,
        )
        for section in ("block", "rescue", "always")
    ]
    + [
        pytest.param(
            """\
            - name: Write several
              ansible.builtin.copy:
                src: "{{ item }}"
                dest: "{{ ansible_env.HOME }}/.local/bin/{{ item }}"
                mode: '0755'
              loop: [other, tool]
            """,
            "",
            id="literal-loop",
        ),
        pytest.param(
            """\
            - name: Write several
              ansible.builtin.template:
                src: "{{ entry.name }}.j2"
                dest: "{{ planted_bin_dir }}/{{ entry.name }}"
                mode: "{{ entry.mode }}"
              loop: "{{ planted_entries }}"
              loop_control:
                loop_var: entry
            """,
            """\
            planted_home: "{{ ansible_env.HOME }}"
            planted_bin_dir: "{{ planted_home }}/.local/bin"
            planted_entries:
              - {name: tool, mode: '0755'}
            """,
            id="role-variables",
        ),
        pytest.param(
            """\
            - name: Write into the directory
              ansible.builtin.copy:
                src: files/tool
                dest: "{{ ansible_env.HOME }}/.local/bin/"
                mode: '0755'
            """,
            "",
            id="directory-destination",
        ),
        pytest.param(
            """\
            - name: Write beside the binary
              ansible.builtin.copy:
                src: tool
                dest: "{{ planted_outer | dirname }}/tool"
                mode: '0755'
            """,
            """\
            planted_binary: "{{ ansible_env.HOME }}/.local/bin/tool"
            planted_alias: "{{ planted_binary }}"
            planted_outer: "{{ planted_alias }}"
            """,
            id="filtered-alias",
        ),
    ],
)
def test_a_planted_conflict_is_found(tmp_path: Path, tasks: str, defaults: str) -> None:
    """A second mode for one name is reported whatever shape writes it.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    tasks : str
        The planted role's tasks.
    defaults : str
        The planted role's defaults.
    """
    _plant(tmp_path, "first", WRITER)
    _plant(tmp_path, "second", tasks, defaults)

    assert scan(tmp_path).conflicts() == {
        "tool": {("first", "0700"), ("second", "0755")}
    }, "the planted writer was missed"


@pytest.mark.parametrize(
    "destination",
    [
        "{{ ansible_env.HOME }}/.local/bin/{{ item.name }}",
        "{{ planted_unknown }}",
        "{{ planted_unknown }}/tool",
        "{{ ansible_env.HOME }}/.local/{{ planted_unknown }}/tool",
    ],
)
def test_a_destination_that_cannot_be_resolved_is_reported(
    tmp_path: Path, destination: str
) -> None:
    """Nothing is skipped silently.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    destination : str
        The planted destination, as written.
    """
    _plant(
        tmp_path,
        "planted",
        f"""\
        - name: Write somewhere
          ansible.builtin.copy:
            src: tool
            dest: "{destination}"
            mode: '0755'
          loop: "{{{{ planted_from_a_lookup }}}}"
        """,
    )

    assert scan(tmp_path).unresolved == {("planted", destination)}, (
        "an unresolved writer was skipped"
    )


@pytest.mark.parametrize(
    "defaults",
    [
        'planted_a: "{{ planted_b }}"\nplanted_b: "{{ planted_a }}"\n',
        'planted_a: "{{ planted_a | dirname }}"\n',
        'planted_a: "{{ ansible_env.HOME }}/.local/bin/{{ planted_unknown }}"\n',
    ],
    ids=["cycle", "self-reference", "partly-known"],
)
def test_a_filter_is_not_applied_to_an_unsettled_value(
    tmp_path: Path, defaults: str
) -> None:
    """Such a destination is reported, never read as some other path.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    defaults : str
        The planted role's defaults.
    """
    destination = "{{ planted_a | dirname }}/tool"
    _plant(
        tmp_path,
        "planted",
        f"""\
        - name: Write beside it
          ansible.builtin.copy:
            src: tool
            dest: "{destination}"
            mode: '0755'
        """,
        defaults,
    )

    found = scan(tmp_path)

    assert (found.unresolved, dict(found.modes)) == (
        {("planted", destination)},
        {},
    ), "a path was made up"


@pytest.mark.parametrize(
    "task",
    [
        'ansible.builtin.get_url: {url: "https://example.com/tool", dest: "%s"}',
        'ansible.builtin.copy: {src: files/, dest: "%s"}',
    ],
    ids=["download", "directory-contents"],
)
def test_a_directory_destination_without_a_file_name_is_reported(
    tmp_path: Path, task: str
) -> None:
    """The task does not say what the file will be called.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    task : str
        A task with a ``%s`` for its destination.
    """
    destination = "{{ ansible_env.HOME }}/.local/bin/"
    _plant(tmp_path, "planted", f"- name: Bring a tool\n  {task % destination}\n")

    found = scan(tmp_path)

    assert (found.unresolved, dict(found.modes)) == (
        {("planted", destination)},
        {},
    ), "a name was made up"


def test_an_archive_unpacked_into_the_directory_is_reported(tmp_path: Path) -> None:
    """The task does not say which names an archive brings.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    """
    destination = "{{ ansible_env.HOME }}/.local/bin"
    _plant(
        tmp_path,
        "planted",
        f"""\
        - name: Unpack tools
          ansible.builtin.unarchive:
            src: tools.tar.gz
            dest: "{destination}"
        """,
    )

    assert scan(tmp_path).unresolved == {("planted", destination)}, (
        "the archive was skipped"
    )


_WRITER_SHAPE = st.tuples(
    st.sampled_from(SPELLINGS), st.sampled_from(SECTIONS), st.sampled_from(HOMES)
)


@settings(max_examples=60, deadline=None)
@given(
    name=st.sampled_from(NAMES),
    shapes=st.tuples(_WRITER_SHAPE, _WRITER_SHAPE),
    modes=MODE_PAIRS,
)
def test_two_modes_for_one_helper_always_conflict(
    name: str, shapes: tuple[tuple[str, str, str], ...], modes: list[str]
) -> None:
    """However two roles spell one destination, their modes are compared.

    Parameters
    ----------
    name : str
        The helper both roles write.
    shapes : tuple[tuple[str, str, str], ...]
        Each role's spelling, task section and home directory spelling.
    modes : list[str]
        Two different modes.
    """
    with tempfile.TemporaryDirectory() as root:
        for role, (kind, section, home), mode in zip(
            ("first", "second"), shapes, modes, strict=True
        ):
            spelled = spell(kind, f"{home}/.local/bin", name)
            arguments = {"src": "source", "dest": spelled.destination, "mode": mode}
            written = task("copy", arguments, section, spelled.loop)
            _plant(Path(root), role, written, spelled.defaults)
        found = scan(Path(root))

    assert found.conflicts() == {name: {("first", modes[0]), ("second", modes[1])}}, (
        f"{shapes} hid a conflict"
    )
    assert not found.unresolved, found.unresolved


@settings(max_examples=60, deadline=None)
@given(
    name=st.sampled_from(NAMES),
    unsettled=st.sampled_from(UNSETTLED),
    section=st.sampled_from(SECTIONS),
    module=st.sampled_from(["copy", "template"]),
)
def test_a_destination_that_is_not_settled_is_always_reported(
    name: str, unsettled: tuple[str, str], section: str, module: str
) -> None:
    """An unknown part is never skipped and never read as some other path.

    Parameters
    ----------
    name : str
        The last part of the path, where the form has one.
    unsettled : tuple[str, str]
        A destination that cannot be settled and the defaults behind it.
    section : str
        The task section.
    module : str
        The writing module.
    """
    form, defaults = unsettled
    destination = form % name if "%s" in form else form
    arguments = {"src": "source", "dest": destination, "mode": "0755"}
    with tempfile.TemporaryDirectory() as root:
        _plant(Path(root), "planted", task(module, arguments, section), defaults)
        found = scan(Path(root))

    assert found.unresolved == {("planted", destination)}, destination
    assert not found.modes, dict(found.modes)


def test_no_two_roles_write_a_helper_with_different_modes() -> None:
    """Every writer of one ``~/.local/bin`` name agrees on its mode."""
    found = scan(COLLECTIONS)

    assert {"agent_tools", "sccache_user"} <= {
        role for role, _ in found.modes["notdeadyet"]
    }, "the scan no longer sees both writers of notdeadyet"
    assert not found.conflicts(), f"writers disagree: {found.conflicts()}"
    assert found.unresolved == UNRESOLVED, (
        "list each destination the scan cannot resolve, or make it resolvable"
    )
