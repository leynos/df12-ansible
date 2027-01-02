"""Read the list of named scratch globs and expand it into candidates."""

import collections.abc as cabc
import glob
import math
import os
import re
import stat
from pathlib import Path

from .sweep import Candidate

# A ``#`` inside a path is part of it.
_COMMENT = re.compile(r"(?:^|\s)#.*")
_DAY = 86_400
# ``/a/b`` is the shallowest path that may be swept.
_LEAST_DEPTH = 2


class ConfigError(ValueError):
    """The configuration names something that must never be swept."""


def parse(text: str, home: str) -> list[tuple[str, float]]:
    """Read ``<glob> <idle days>`` lines.

    ``#`` at the start of a line, or after white space, begins a comment.

    Returns
    -------
    list of tuple
        Each glob with its idle age in seconds.

    Raises
    ------
    ConfigError
        If a line is malformed, its days are not positive, or its glob is not
        an absolute path at least two components below the root and outside
        the home directory's own parents.

    Examples
    --------
    >>> parse("~/.cache/x-* 7", "/home/a")
    [('/home/a/.cache/x-*', 604800.0)]
    """
    rules = []
    for number, line in enumerate(text.splitlines(), 1):
        if not (fields := _COMMENT.sub("", line).split()):
            continue
        try:
            pattern, days = fields
            idle = float(days) * _DAY
        except ValueError as error:
            msg = f"line {number}: expected '<glob> <idle days>'"
            raise ConfigError(msg) from error
        if pattern == "~" or pattern.startswith("~/"):
            pattern = f"{home}{pattern[1:]}"
        if not _is_age(idle) or not _is_safe_pattern(pattern, home):
            msg = f"line {number}: refusing {fields[0]!r} with {days} days"
            raise ConfigError(msg)
        rules.append((pattern, idle))
    return rules


def _is_age(seconds: float) -> bool:
    """Report whether an idle age can be compared with a file's time.

    Returns
    -------
    bool
        ``False`` for zero, negative, infinite and not-a-number ages.
    """
    return math.isfinite(seconds) and seconds > 0


def _is_safe_pattern(pattern: str, home: str) -> bool:
    """Report whether a glob stays clear of broad directories.

    Returns
    -------
    bool
        Whether it may be swept.
    """
    parts = pattern.split("/")
    is_absolute = not parts[0]
    is_plain = not {".", ".."}.intersection(parts) and "**" not in pattern
    literal = os.path.normpath(pattern)
    is_deep = literal.count("/") >= _LEAST_DEPTH
    holds_home = f"{home}/".startswith(f"{literal}/")
    return all((is_absolute, is_plain, is_deep, not holds_home))


def load(
    path: Path,
    *,
    unseen: cabc.Callable[[str, OSError], object],
    remove_git: bool = False,
) -> cabc.Iterator[Candidate]:
    """Yield the directories the configuration file's globs match.

    A match that cannot be looked at is not yielded; ``unseen`` is told of it.

    Yields
    ------
    Candidate
        Each real directory matched, once.

    Examples
    --------
    >>> list(load(Path("/nonexistent"), unseen=print))
    Traceback (most recent call last):
    ...
    FileNotFoundError: [Errno 2] No such file or directory: '/nonexistent'
    """
    home = os.path.realpath(Path.home())
    seen: set[str] = set()
    for pattern, idle in parse(path.read_text(encoding="utf-8"), home):
        for match in sorted(glob.glob(pattern)):  # ruff: ignore[glob] - patterns are absolute strings
            match = match.rstrip("/")
            if match in seen:
                continue
            try:
                wanted = _is_candidate(match, home)
            except OSError as error:
                seen.add(match)
                unseen(match, error)
                continue
            if wanted:
                seen.add(match)
                yield Candidate(match, idle, remove_git=remove_git)


def _is_candidate(match: str, home: str) -> bool:
    """Report whether a match is a real directory that does not hold home.

    A match that is there and cannot be looked at raises the ``OSError``, so
    that the caller can report it.

    Returns
    -------
    bool
        Whether it may be swept.
    """
    try:
        status = os.lstat(match)
    except FileNotFoundError:
        # Gone since the glob read its name.
        return False
    if not stat.S_ISDIR(status.st_mode):
        return False
    return not f"{home}/".startswith(f"{match}/")
