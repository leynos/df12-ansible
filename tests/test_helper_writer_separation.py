"""Hold which destinations with unsettled parts the helper scan reports.

A destination is reported when some value of its unsettled parts gives a helper
path, and stays quiet when none can. The property starts from a helper path and
cuts holes in it, so that each generated destination has such a value.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from helper_writer_scan import scan
from helper_writer_strategies import NAMES, task
from hypothesis import given, settings
from hypothesis import strategies as st

_SCRATCH = """\
- name: Make a scratch directory
  ansible.builtin.tempfile:
    state: directory
  register: scratch
"""


@pytest.mark.parametrize(
    "destination",
    [
        "{{ scratch.path }}/{{ planted_unknown }}",
        "{{ scratch.path }}/.{{ planted_unknown }}/bin/tool",
        "/usr/local/src/tool-{{ planted_unknown }}.tar.xz",
        "/var/cache/planted/{{ planted_unknown }}",
        "/etc/{{ planted_unknown }}.d/tool.conf",
        "~/.config/{{ planted_unknown }}.conf/tool",
        "{{ planted_unknown }}/lib/tool.conf",
        "~/.local/share/{{ planted_unknown }}/x.db",
        "/{{ planted_unknown }}/.coderabbit/auth.json",
    ],
)
def test_a_provably_separate_destination_stays_quiet(
    tmp_path: Path, destination: str
) -> None:
    """A temporary, or a literal directory elsewhere, is not the shared one.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    destination : str
        Where the planted task writes.
    """
    role = tmp_path / "planted/roles/planted/tasks"
    role.mkdir(parents=True)
    arguments = {"src": "source", "dest": destination, "mode": "0755"}
    (role / "main.yml").write_text(
        _SCRATCH + task("copy", arguments, ""), encoding="utf-8"
    )

    found = scan(tmp_path)

    assert not found.unresolved, found.unresolved
    assert not found.modes, dict(found.modes)


def _plant_writer(root: Path, role: str, destination: str, mode: str) -> None:
    """Write a role that copies ``tool`` to ``destination`` with ``mode``."""
    tasks = root / "planted/roles" / role / "tasks"
    tasks.mkdir(parents=True)
    arguments = {"src": "files/tool", "dest": destination, "mode": mode}
    (tasks / "main.yml").write_text(
        _SCRATCH + task("copy", arguments, ""), encoding="utf-8"
    )


@pytest.mark.parametrize(
    "destination",
    [
        "{{ ansible_env.HOME }}/.local/bin//tool",
        "{{ ansible_env.HOME }}/.local/./bin/tool",
        "{{ ansible_env.HOME }}//.local/bin/tool",
        "{{ ansible_env.HOME }}/.local//bin/",
    ],
)
def test_equivalent_spellings_of_one_helper_are_compared(
    tmp_path: Path, destination: str
) -> None:
    """A doubled separator or a ``.`` part names the same file.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    destination : str
        The second role's spelling.
    """
    _plant_writer(tmp_path, "first", "{{ ansible_env.HOME }}/.local/bin/tool", "0700")
    _plant_writer(tmp_path, "second", destination, "0755")

    assert scan(tmp_path).conflicts() == {
        "tool": {("first", "0700"), ("second", "0755")}
    }, "the second spelling was not compared"


@pytest.mark.parametrize(
    "destination",
    [
        "{{ scratch.path }}/.local/bin/tool",
        "/etc/.local/bin/tool",
        "/var/cache/planted/.local/bin/tool",
    ],
)
def test_a_local_bin_outside_a_home_is_not_a_helper(
    tmp_path: Path, destination: str
) -> None:
    """Such a writer neither conflicts with a helper nor goes unresolved.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    destination : str
        A ``.local/bin`` path that lies in no home.
    """
    _plant_writer(tmp_path, "first", "{{ ansible_env.HOME }}/.local/bin/tool", "0700")
    _plant_writer(tmp_path, "second", destination, "0755")

    found = scan(tmp_path)

    assert dict(found.modes) == {"tool": {("first", "0700")}}, dict(found.modes)
    assert not found.unresolved, found.unresolved


@pytest.mark.parametrize(
    "part",
    [
        "{{ suffix | default('}}') }}",
        '{{ suffix | default("}}") }}',
        "{{ suffix | default('\\'}}') }}",
        "{{ {'a': {'b': suffix}}.a.b }}",
    ],
)
def test_a_delimiter_inside_an_expression_does_not_hide_a_helper(
    tmp_path: Path, part: str
) -> None:
    """A ``}}`` in a string or a literal leaves no text behind to misread.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    part : str
        The expression standing for the end of ``bin``.
    """
    _plant_writer(tmp_path, "first", "~/.local/bin/notdeadyet", "0700")
    destination = f"{{{{ ansible_env.HOME }}}}/.local/b{part}/notdeadyet"
    _plant_writer(tmp_path, "second", destination, "0755")

    found = scan(tmp_path)

    assert found.unresolved or found.conflicts(), "the second writer was dropped"


_HOME_PATHS = (
    "~",
    "/root",
    "/home/someone",
    "/var/lib/service",
    "/srv/app",
    "/opt/a/deep/home",
)
_HOLES = (
    "{{{{ planted_unknown | default('{}') }}}}",
    "{{% if planted_flag %}}{}{{% endif %}}",
    "{{{{ planted_unknown | default('}}}}{}') }}}}",
    '{{{{ planted_unknown | default("}}}}{}") }}}}',
    "{{{{ planted_unknown | default('\\'}}}}{}') }}}}",
    "{{{{ {{'a': {{'b': '{}'}}}}.a.b }}}}",
)


@st.composite
def _punched(draw: st.DrawFn) -> tuple[str, str]:
    """Draw a helper path and replace up to three stretches of it with parts."""
    name = draw(st.sampled_from(NAMES))
    path = f"{draw(st.sampled_from(_HOME_PATHS))}/.local/bin/{name}"
    cuts = sorted(
        draw(st.lists(st.integers(0, len(path)), min_size=2, max_size=6, unique=True))
    )
    written, at = "", 0
    for start, end in zip(cuts[::2], cuts[1::2], strict=False):
        written += path[at:start] + draw(st.sampled_from(_HOLES)).format(
            path[start:end]
        )
        at = end
    return name, written + path[at:]


@settings(max_examples=300, deadline=None)
@given(case=_punched())
def test_a_path_that_could_be_a_helper_is_reported(case: tuple[str, str]) -> None:
    """The text each part stands for would give a helper, so it is not dropped.

    Parameters
    ----------
    case : tuple[str, str]
        The helper's name and the destination with parts punched into it.
    """
    name, destination = case
    with tempfile.TemporaryDirectory() as root:
        role = Path(root) / "planted/roles/planted/tasks"
        role.mkdir(parents=True)
        arguments = {"src": "source", "dest": destination, "mode": "0755"}
        (role / "main.yml").write_text(task("copy", arguments, ""), encoding="utf-8")
        found = scan(Path(root))

    assert found.unresolved or set(found.modes) == {name}, destination
    assert set(found.modes) <= {name}, dict(found.modes)
