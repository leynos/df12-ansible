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
