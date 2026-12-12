"""Run the migration comparison against crafted trees.

``lody_storage.yml`` verifies the migrated data with an ``rsync`` dry run
before it deletes the rollback copy. ``test_agent_tools_lody_storage_migration``
pins the flags that command passes; this module executes the same command
against trees with known differences, so each guarantee is measured rather
than inferred from a flag list.

The cases are the losses the comparison exists to catch. A short-lived writer
can rewrite a file in place, leaving the same size and modification time, or
delete an entry whose parent directory's timestamp never moved. Both pass the
quick size-and-time check, and both would let the role delete the only other
copy. Where it applies, each test also runs the command with ``--checksum``
and ``--delete`` removed, which shows the case is a real regression rather
than a difference the quick check would already have reported.
"""

import os
import re
import subprocess
import typing as typ
from pathlib import Path

import jinja2
import pytest
from lody_storage_task_utils import (
    block_task as _block_task,
)
from test_yaml_task_utils import task_fires, task_module

_COMPARISON_TASK = "Compare the migrated data with the pre-migration copy"
_FIRST_DIFFERENCE_TASK = "Record the first difference reported by the comparison"

# A fixed timestamp shared by every fixture file. Equal timestamps and equal
# sizes are what the quick check compares, so they are the trap being set.
_STAMP = 1_700_000_000


def _comparison_argv(aside: Path, mounted: Path) -> list[str]:
    """Return the role's comparison command aimed at two real trees.

    Parameters
    ----------
    aside
        The tree standing in for the pre-migration copy.
    mounted
        The tree standing in for the migrated data.

    Returns
    -------
    list[str]
        The task's own ``argv``, with the role's template variables replaced
        by the two paths plus the trailing separator each source operand
        carries, so ``rsync`` compares the trees' contents rather than the
        directories themselves.
    """
    argv = typ.cast(
        "list[str]",
        task_module(_block_task(_COMPARISON_TASK), "ansible.builtin.command")["argv"],
    )
    substitutions = {
        "lody_aside_path": f"{aside}/",
        "lody_mount_point": f"{mounted}/",
    }
    for source, operand in substitutions.items():
        argv = [operand if source in item else item for item in argv]
    return argv


def _quick_argv(aside: Path, mounted: Path) -> list[str]:
    """Return the comparison with the exhaustive flags removed.

    This is the command the role ran before the flags were added: a
    size-and-modification-time check that leaves destination-only entries
    alone. A test runs it to prove the difference it exercises would otherwise
    pass.
    """
    return [
        item
        for item in _comparison_argv(aside, mounted)
        if item not in {"--checksum", "--delete"}
    ]


def _rsync(argv: list[str]) -> list[str]:
    """Run one dry-run comparison and return its reported lines.

    Parameters
    ----------
    argv
        A complete ``rsync`` command built for a real pair of trees.

    Returns
    -------
    list[str]
        The ``--itemize-changes`` lines, empty when the trees agree.
    """
    completed = subprocess.run(argv, check=True, capture_output=True, text=True)
    return [line for line in completed.stdout.splitlines() if line]


def _write(path: Path, content: str) -> None:
    """Write one fixture file carrying the shared timestamp.

    Parameters
    ----------
    path
        Destination path; its parent must already exist.
    content
        The file's exact bytes, so a caller can hold the size constant.
    """
    path.write_text(content, encoding="utf-8")
    os.utime(path, (_STAMP, _STAMP))
    # Creating an entry moves its parent's time, and rsync compares directory
    # times to the whole second. Two trees built by separate real-clock writes
    # would otherwise differ whenever a second boundary fell between them,
    # and the control case would report the root itself as changed.
    os.utime(path.parent, (_STAMP, _STAMP))


def _tree_pair(tmp_path: Path) -> tuple[Path, Path]:
    """Create two trees holding the same single file.

    Parameters
    ----------
    tmp_path
        pytest's per-test temporary directory.

    Returns
    -------
    tuple[Path, Path]
        The pre-migration tree and the migrated tree, both holding
        ``shared.txt`` with identical bytes and metadata.
    """
    aside = tmp_path / "aside"
    mounted = tmp_path / "mounted"
    aside.mkdir()
    mounted.mkdir()
    for root in (aside, mounted):
        _write(root / "shared.txt", "same\n")
    return aside, mounted


def test_identical_trees_report_nothing(tmp_path: Path) -> None:
    """A faithful copy must pass, or every migration would be refused.

    The fixtures match in size, timestamp, owner and hard-link count. This is
    the control case: without it, a comparison that always reported a
    difference would satisfy every regression test below.
    """
    aside, mounted = _tree_pair(tmp_path)
    assert _rsync(_comparison_argv(aside, mounted)) == [], (
        "an unchanged tree must produce no differences"
    )


def test_an_equal_size_equal_time_rewrite_is_reported(tmp_path: Path) -> None:
    """Content must be compared, not just size and modification time.

    An editor that rewrites a file in place can leave both unchanged. The
    bytes differ, so the migration is not faithful and the rollback copy must
    be kept rather than deleted.
    """
    aside, mounted = _tree_pair(tmp_path)
    _write(aside / "shared.txt", "left\n")
    _write(mounted / "shared.txt", "rght\n")
    for path in (aside / "shared.txt", mounted / "shared.txt"):
        assert path.stat().st_size == 5, "the fixtures must share one size"
        assert path.stat().st_mtime == _STAMP, "and one modification time"

    assert _rsync(_quick_argv(aside, mounted)) == [], (
        "the quick check passes this pair; the case only means something "
        "while that stays true"
    )
    reported = _rsync(_comparison_argv(aside, mounted))
    assert len(reported) == 1, f"exactly one entry changed; got {reported!r}"
    assert reported[0].startswith(">fc"), reported[0]


def test_an_entry_only_the_destination_holds_is_reported(tmp_path: Path) -> None:
    """A deletion from the source must be reported even if no stamp moved.

    ``rsync`` names an extra destination entry only when the parent
    directory's timestamp exposes it, so a writer that added and removed a
    file within one timestamp tick leaves nothing behind. ``--delete`` asks
    for the comparison the role actually needs: whether the destination holds
    anything the source does not.
    """
    aside, mounted = _tree_pair(tmp_path)
    _write(mounted / "ghost.txt", "ghost\n")

    assert _rsync(_quick_argv(aside, mounted)) == [], (
        "the quick check ignores destination-only entries"
    )
    assert _rsync(_comparison_argv(aside, mounted)) == ["*deleting   ghost.txt"], (
        "the extra entry must be reported with its deletion flag and padding"
    )


@pytest.mark.parametrize(
    ("first", "expected"),
    [
        pytest.param("*deleting   ghost.txt", "ghost.txt", id="deletion"),
        pytest.param(">fc........ shared.txt", "shared.txt", id="changed"),
    ],
)
def test_the_reported_path_drops_either_row_shape(first: str, expected: str) -> None:
    """The role's diagnostic must name a path, not a change-flags column.

    Changed entries and deletions are itemized in different shapes, and either
    can be the first row ``rsync`` prints. The operator reading
    ``[lody-storage-migration-mismatch]`` must be sent to a file that exists.
    This renders the role's own expression rather than restating its regular
    expression in the test.
    """
    expression = str(
        task_module(_block_task(_FIRST_DIFFERENCE_TASK), "ansible.builtin.set_fact")[
            "agent_tools_lody_migration_first_difference"
        ]
    )
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.filters["regex_replace"] = lambda value, pattern, replacement: re.sub(
        pattern, replacement, value
    )
    rendered = environment.from_string(expression).render(
        agent_tools_lody_migration_diff={"stdout_lines": [first, ">f........ keep.txt"]}
    )
    assert rendered.strip() == expected, (
        f"the {first.split()[0]!r} row must strip to its path; got {rendered!r}"
    )


@pytest.mark.parametrize(
    ("difference", "expected"),
    [
        pytest.param(None, False, id="faithful-copy"),
        pytest.param("rewrite", True, id="equal-size-equal-time-rewrite"),
        pytest.param("destination-only", True, id="destination-only-entry"),
    ],
)
def test_real_comparison_output_decides_the_refusal(
    tmp_path: Path, difference: str | None, expected: bool
) -> None:
    """The refusal must fire on real ``rsync`` output, not only on typed rows.

    The migration's safety property is a chain: ``rsync`` reports a difference,
    the role records it, and the refusal keeps the rollback copy. A test that
    supplies typed itemize lines pins the last link and leaves the first two
    untested, so a comparison that silently stopped reporting would still
    pass. This builds the trees, runs the role's own command, and feeds its
    real output to the role's own ``when``.

    The control case is ``faithful-copy``: an unchanged pair must leave the
    refusal dormant, or every migration would stop and the case would prove
    nothing.
    """
    aside, mounted = _tree_pair(tmp_path)
    # No default arm: `faithful-copy` must leave the pair untouched, and a
    # catch-all would quietly turn a new case into a copy of the control.
    match difference:
        case "rewrite":
            _write(aside / "shared.txt", "left\n")
            _write(mounted / "shared.txt", "rght\n")
        case "destination-only":
            _write(mounted / "ghost.txt", "ghost\n")

    reported = _rsync(_comparison_argv(aside, mounted))
    variables: dict[str, object] = {
        "agent_tools_lody_storage_action": "migrate",
        "ansible_check_mode": False,
        "agent_tools_lody_migration_diff": {"stdout_lines": reported},
    }
    refusal = _block_task(
        "Fail when the migrated data differs from the pre-migration copy"
    )
    assert task_fires(refusal, variables) is expected, (
        f"the refusal must be {expected} for a {difference or 'faithful'} pair; "
        f"rsync reported {reported!r}"
    )
