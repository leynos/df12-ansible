"""Hold every writer of one ``~/.local/bin`` name to one mode.

The roles' task files are read, not run, so this reaches writers that the order
test in ``test_shared_path_modes.py`` does not execute. It reads the ``copy``,
``template``, ``get_url``, ``file`` and ``unarchive`` tasks; a command that
installs something is outside its reach. A destination that the scan cannot
resolve is reported, and the ones known to exist are listed here.
"""

from __future__ import annotations

import collections
import dataclasses
import re
import textwrap
import typing as typ
from pathlib import Path

import pytest
import yaml
from test_yaml_task_utils import load_yaml_tasks

if typ.TYPE_CHECKING:
    import collections.abc as cabc

REPO_ROOT = Path(__file__).resolve().parents[1]
COLLECTIONS = REPO_ROOT / "ansible/ansible_collections/df12"
_WRITERS = ("copy", "template", "get_url", "file", "unarchive")
_REFERENCE = re.compile(
    r"\{\{\s*(?P<name>[A-Za-z_][\w.]*)\s*(?P<filter>\|\s*dirname\s*)?\}\}"
)
# The home directory, however the role spells it.
_HOME = re.compile(r"\{\{(?:(?!\}\}).)*?\b(?:HOME|user_dir)\b(?:(?!\}\}).)*\}\}")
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


@dataclasses.dataclass(slots=True)
class Scan:
    """What the task files under one collections directory write."""

    modes: dict[str, set[tuple[str, str]]] = dataclasses.field(
        default_factory=lambda: collections.defaultdict(set)
    )
    unresolved: set[tuple[str, str]] = dataclasses.field(default_factory=set)

    def conflicts(self) -> dict[str, set[tuple[str, str]]]:
        """Return the names whose writers do not agree on a mode."""
        return {
            name: writers
            for name, writers in self.modes.items()
            if len({mode for _, mode in writers}) > 1
        }


def _load_variables(role: Path) -> dict[str, object]:
    """Return the role's defaults and vars."""
    variables: dict[str, object] = {}
    for directory in ("defaults", "vars"):
        for path in sorted((role / directory).rglob("*.yml")):
            variables.update(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    for name, value in list(variables.items()):
        if isinstance(value, dict):
            variables |= {f"{name}.{key}": entry for key, entry in value.items()}
    return variables


def _walk(tasks: list[dict[str, object]]) -> cabc.Iterator[dict[str, object]]:
    """Yield every task, including those in ``block``, ``rescue`` and ``always``."""
    for task in tasks:
        yield task
        for section in ("block", "rescue", "always"):
            yield from _walk(typ.cast("list[dict[str, object]]", task.get(section, [])))


def _expand(text: str, variables: cabc.Mapping[str, object]) -> str:
    """Substitute the plain ``{{ name }}`` references that ``variables`` settle."""

    def value(match: re.Match[str]) -> str:
        """Return the replacement for one reference, or the reference itself."""
        found = variables.get(match["name"])
        if not isinstance(found, str):
            return match[0]
        if match["filter"]:
            return found.rsplit("/", 1)[0]
        return found

    for _ in range(10):
        expanded = _REFERENCE.sub(value, _HOME.sub("~", text))
        if expanded == text:
            break
        text = expanded
    return text


def _loop_scopes(
    task: dict[str, object], variables: dict[str, object]
) -> list[dict[str, object]]:
    """Return the variables of each pass of a task, as far as they are written."""
    loop = task.get("loop", task.get("with_items"))
    if isinstance(loop, str) and (match := _REFERENCE.fullmatch(loop)):
        loop = variables.get(match["name"])
    if not isinstance(loop, list):
        return [variables]
    control = typ.cast("dict[str, str]", task.get("loop_control", {}))
    variable = control.get("loop_var", "item")
    scopes = []
    for item in loop:
        scope = {**variables, variable: item}
        if isinstance(item, dict):
            scope |= {f"{variable}.{key}": value for key, value in item.items()}
        scopes.append(scope)
    return scopes


def _writes(task: dict[str, object]) -> tuple[str, dict[str, object]] | None:
    """Return the destination and arguments of a task that writes a file."""
    for module in _WRITERS:
        arguments = task.get(f"ansible.builtin.{module}", task.get(module))
        if not isinstance(arguments, dict):
            continue
        if module == "unarchive":
            # A directory destination: the archive holds the names.
            return f"{arguments.get('dest', '')}", arguments | {"archive": True}
        if module != "file":
            return str(arguments.get("dest", "")), arguments
        # A directory or link has no helper mode of its own.
        if arguments.get("state", "file") in {"file", "touch"} and "mode" in arguments:
            return str(arguments.get("path", arguments.get("dest", ""))), arguments
    return None


def _helper_name(destination: str, source: object) -> str | None:
    """Return the ``~/.local/bin`` name an expanded destination writes.

    An empty string means the destination is elsewhere, and ``None`` that it
    cannot be told.
    """
    if destination.startswith(("{{", "~/{{", "~/.local/{{")):
        return None
    if destination.endswith("/.local/bin"):
        destination += "/"
    _, found, name = destination.partition("/.local/bin/")
    if not found:
        return ""
    name = name or str(source).rsplit("/", 1)[-1]
    return None if "{{" in name else name


def _role_context(role: Path) -> tuple[list[dict[str, object]], dict[str, object]]:
    """Return every task of the role and the variables that settle names."""
    files = [*(role / "tasks").rglob("*.yml"), *(role / "handlers").rglob("*.yml")]
    tasks = [task for path in sorted(files) for task in _walk(load_yaml_tasks(path))]
    variables = _load_variables(role)
    # A temporary directory the role makes is not ``~/.local/bin``.
    variables |= {
        f"{task['register']}.path": "<temporary>/made"
        for task in tasks
        if "ansible.builtin.tempfile" in task and "register" in task
    }
    return tasks, variables


def _writing_tasks(
    tasks: list[dict[str, object]],
) -> cabc.Iterator[tuple[dict[str, object], tuple[str, dict[str, object]]]]:
    """Yield each task that writes a file, with what it writes."""
    for task in tasks:
        if (write := _writes(task)) is not None:
            yield task, write


def _scan_role(role: Path, found: Scan) -> None:
    """Add the writers in one role's tasks and handlers to ``found``."""
    tasks, variables = _role_context(role)
    for task, (written, arguments) in _writing_tasks(tasks):
        for scope in _loop_scopes(task, variables):
            name = _helper_name(_expand(written, scope), arguments.get("src"))
            if name and arguments.get("archive"):
                name = None
            if name is None:
                found.unresolved.add((role.name, written))
            elif name:
                mode = _expand(str(arguments.get("mode")), scope)
                found.modes[name].add((role.name, mode))


def scan(root: Path) -> Scan:
    """Scan every role under ``root`` for writers of ``~/.local/bin`` names."""
    found = Scan()
    for role in sorted(root.glob("*/roles/*")):
        _scan_role(role, found)
    return found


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
    ],
)
def test_a_planted_conflict_is_found(tmp_path: Path, tasks: str, defaults: str) -> None:
    """A second mode for one name is reported whatever shape writes it."""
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
    """Nothing is skipped silently."""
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


def test_an_archive_unpacked_into_the_directory_is_reported(tmp_path: Path) -> None:
    """The task does not say which names an archive brings."""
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
