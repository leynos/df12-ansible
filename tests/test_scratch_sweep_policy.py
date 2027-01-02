"""The decision about one entry, on values held in memory.

``tree.protects`` is given what was read about an entry and says whether it
keeps the tree; reading the filesystem is tested with the walk.
"""

import dataclasses as dc
import os
import stat
from pathlib import Path

import pytest
from scratch_sweep import cli
from scratch_sweep.sweep import Report
from scratch_sweep.tree import Facts, Rules, facts_of, protects
from scratch_sweep.verdicts import Reason

_RULES = Rules(uid=1000, newest_allowed=100.0)
_IDLE_FILE = Facts(
    kind=stat.S_IFREG, owner=1000, changed=100.0, identity=(1, 2), links=1, blocks=8
)


@pytest.mark.parametrize("kind", [stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK])
def test_an_idle_entry_of_the_owner_does_not_keep_the_tree(kind: int) -> None:
    """Changed exactly at the limit is idle."""
    facts = dc.replace(_IDLE_FILE, kind=kind)
    assert protects(facts, _RULES, in_use=False) is None, facts


@pytest.mark.parametrize(
    ("change", "in_use", "reason"),
    [
        ({"owner": 0}, False, Reason.FOREIGN_OWNER),
        ({"kind": stat.S_IFSOCK}, False, Reason.SPECIAL_FILE),
        ({"kind": stat.S_IFIFO}, False, Reason.SPECIAL_FILE),
        ({"kind": stat.S_IFBLK}, False, Reason.SPECIAL_FILE),
        ({"kind": stat.S_IFCHR}, False, Reason.SPECIAL_FILE),
        ({"changed": 100.5}, False, Reason.RECENT),
        ({}, True, Reason.IN_USE),
        # Where several apply, the first of these is reported.
        (
            {"owner": 0, "kind": stat.S_IFSOCK, "changed": 101.0},
            True,
            Reason.FOREIGN_OWNER,
        ),
        ({"kind": stat.S_IFSOCK, "changed": 101.0}, True, Reason.SPECIAL_FILE),
        ({"changed": 101.0}, True, Reason.RECENT),
    ],
)
def test_what_keeps_a_tree(
    change: dict[str, object], *, in_use: bool, reason: Reason
) -> None:
    """Each reason, from values alone."""
    facts = dc.replace(_IDLE_FILE, **change)
    assert protects(facts, _RULES, in_use=in_use) == reason, facts


def test_the_change_time_of_a_renamed_top_is_left_out(tmp_path: Path) -> None:
    """The rename moved it; the modification time still counts."""
    os.utime(tmp_path, (50.0, 50.0))
    status = tmp_path.stat()
    assert facts_of(status, renamed=True).changed == pytest.approx(50.0), "mtime"
    found = facts_of(status, renamed=False)
    assert found.changed == status.st_ctime, "the later of the two expected"
    assert (found.kind, found.owner, found.identity) == (
        stat.S_IFDIR,
        status.st_uid,
        (status.st_dev, status.st_ino),
    ), found
    assert (found.links, found.blocks) == (status.st_nlink, status.st_blocks), found


@pytest.mark.parametrize("hidden", [0, 3])
def test_the_report_always_gives_the_count_of_hidden_processes(hidden: int) -> None:
    """Zero must be told apart from not reported."""
    lines = cli.render(
        Report(hidden_processes=hidden), dry_run=False, verbose=False
    ).splitlines()
    assert lines[0] == "removed 0 directories, about 0 bytes; kept 0", lines
    assert lines[-1].startswith(f"processes not inspectable: {hidden} ("), lines
