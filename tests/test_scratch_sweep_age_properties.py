"""Properties of the glob list and of the age rule over generated inputs.

Trees are built below pytest's temporary directory. Change times are real, so
the age rule is tried by moving the clock, never by waiting.
"""

import contextlib
import math
import os
from pathlib import Path

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from scratch_sweep import config
from scratch_sweep.activity import Snapshot
from scratch_sweep.judging import Candidate, Policy, judge
from scratch_sweep.verdicts import Kept, Reason
from scratch_sweep_support import DAY

_HOME = "/home/owner"
_NAMES = st.sampled_from(["a", "b", ".cache", "x-*", "?", "[ab]"])
_SEGMENTS = st.one_of(_NAMES, st.sampled_from(["", ".", "..", "**", "home", "owner"]))
_PATTERNS = st.builds(
    lambda start, parts: start + "/".join(parts),
    st.sampled_from(["", "/", "~", "~/", "/home/", "/home/owner/"]),
    st.lists(_SEGMENTS, max_size=4),
).filter(bool)
_DAYS = st.one_of(
    st.floats().map(repr), st.sampled_from(["7", "0", "-1", "1e308", "nan", "soon"])
)
# Anything that does not end the line.
_COMMENTS = st.text(st.characters(exclude_categories=("Cc", "Cs", "Zl", "Zp")))
_BROAD = st.one_of(
    st.sampled_from(["/", "/a", "/home", _HOME, "~", "~/", "/home/*/../owner"]),
    _NAMES,
    st.sampled_from(["/a/b/..", "/a/b/.", "/a/b/**"]),
)


def _outcome(text: str) -> list[tuple[str, float]] | str:
    """Return what the list reads as, or the refusal."""
    try:
        return config.parse(text, _HOME)
    except config.ConfigError as error:
        return str(error)


@given(pattern=_PATTERNS, days=_DAYS)
@example(pattern="/a/b", days="nan")
def test_an_accepted_line_has_a_positive_and_finite_age(
    pattern: str, days: str
) -> None:
    """Nothing else is raised, and no age that cannot be compared is let by."""
    with contextlib.suppress(config.ConfigError):
        for _, idle in config.parse(f"{pattern} {days}", _HOME):
            assert math.isfinite(idle), idle
            assert idle > 0, idle


@given(parts=st.lists(_SEGMENTS, max_size=4), slash=st.booleans())
@example(parts=[], slash=False)
def test_what_a_tilde_expands_to_stays_below_the_home(
    parts: list[str], *, slash: bool
) -> None:
    """Never the home itself, and never above or beside it."""
    written = "~" + ("/" if slash or parts else "") + "/".join(parts)
    with contextlib.suppress(config.ConfigError):
        ((found, _),) = config.parse(f"{written} 1", _HOME)
        assert os.path.normpath(found).startswith(f"{_HOME}/"), found


@given(pattern=_BROAD)
@example(pattern="/a")
def test_a_pattern_that_reaches_too_far_is_refused(pattern: str) -> None:
    """Relative, shallow, dotted, recursive, or holding the home."""
    with pytest.raises(config.ConfigError):
        config.parse(f"{pattern} 7", _HOME)


@given(pattern=_PATTERNS, days=_DAYS, comment=_COMMENTS)
@example(pattern="/a/b", days="7", comment="note")
def test_a_trailing_comment_changes_nothing(
    pattern: str, days: str, comment: str
) -> None:
    """With it or without it, the line reads the same."""
    line = f"{pattern} {days}"
    assert _outcome(f"{line} #{comment}") == _outcome(line), comment


# Hours from now for each modification time; a change time is always now.
_HOURS = st.integers(min_value=-48, max_value=48).filter(bool)
_AGED = st.lists(
    st.tuples(st.lists(st.sampled_from(["d", "e"]), max_size=3), _HOURS, _HOURS),
    min_size=1,
    max_size=5,
)
_MARGIN = 1800.0


def _build(base: Path, entries: list[tuple[list[str], int, int]]) -> Path:
    """Return a tree whose files and directories have the given mtimes."""
    tree = base / "tree"
    tree.mkdir()
    hours: dict[Path, int] = {}
    for number, (directories, file_hours, directory_hours) in enumerate(entries):
        parent = tree.joinpath(*directories)
        parent.mkdir(parents=True, exist_ok=True)
        (parent / f"f{number}").write_text("data")
        hours[parent / f"f{number}"] = file_hours
        hours[parent] = directory_hours
    now = tree.stat().st_mtime
    for path in sorted(hours, key=lambda p: len(p.parts), reverse=True):
        os.utime(path, (now, now + hours[path] * 3600))
    return tree


def _newest(tree: Path) -> float:
    """Return the latest modification or change time anywhere in the tree."""
    found = [path.lstat() for path in (tree, *tree.rglob("*"))]
    return max(max(status.st_mtime, status.st_ctime) for status in found)


def _verdict(tree: Path, now: float) -> str:
    """Judge the tree as if the time were ``now``."""
    policy = Policy(clock=lambda: now)
    try:
        judge(Candidate(str(tree), DAY), Snapshot(), policy)
    except Kept as kept:
        return kept.reason
    return "idle"


@settings(max_examples=30, deadline=None)
@given(entries=_AGED)
@example(entries=[(["d"], -48, -48)])
# Every modification time is old, the top's too: only a change time is recent.
@example(entries=[([], -48, -48)])
def test_a_tree_is_idle_only_once_its_newest_time_is_old(
    tmp_path_factory: pytest.TempPathFactory,
    entries: list[tuple[list[str], int, int]],
) -> None:
    """The later of the two times, at any depth, decides."""
    tree = _build(tmp_path_factory.mktemp("aged"), entries)
    limit = _newest(tree) + DAY
    assert _verdict(tree, limit - _MARGIN) == Reason.RECENT, "judged idle too soon"
    assert _verdict(tree, limit + _MARGIN) == "idle", "kept past the idle age"


@settings(max_examples=30, deadline=None)
@given(entries=_AGED, accessed=st.lists(_HOURS, min_size=1, max_size=5))
@example(entries=[(["d"], -48, -48)], accessed=[48])
def test_access_times_never_change_the_verdict(
    tmp_path_factory: pytest.TempPathFactory,
    entries: list[tuple[list[str], int, int]],
    accessed: list[int],
) -> None:
    """Reading a tree, however lately, does not keep it."""
    tree = _build(tmp_path_factory.mktemp("read"), entries)
    limit = _newest(tree) + DAY
    for number, path in enumerate((tree, *tree.rglob("*"))):
        status = path.lstat()
        when = limit - DAY + accessed[number % len(accessed)] * 3600
        os.utime(path, ns=(int(when * 1e9), status.st_mtime_ns))
    assert _verdict(tree, limit - _MARGIN) == Reason.RECENT, "judged idle too soon"
    assert _verdict(tree, limit + _MARGIN) == "idle", "kept for having been read"
