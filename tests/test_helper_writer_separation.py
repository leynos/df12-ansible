"""Keep the helper scan quiet where a path cannot lead to ``~/.local/bin``.

A destination with an unsettled part is reported when that part could still
lead there. These are the ones that provably cannot.
"""

from __future__ import annotations

import typing as typ

import pytest
from helper_writer_scan import scan
from helper_writer_strategies import task

if typ.TYPE_CHECKING:
    from pathlib import Path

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
