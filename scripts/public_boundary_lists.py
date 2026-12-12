"""Classify tracked paths against the manifest, private and split-pending lists.

A path may match any number of the three lists; the guard requires exactly
one (``INV-MANIFEST-TOTAL``), and this module reports the paths that do not.
"""

from __future__ import annotations

import collections
import dataclasses as dc
import typing as typ

from public_boundary_globs import PathPattern, matches_any, parse_path_list

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "PENDING",
    "PRIVATE",
    "PUBLIC",
    "Classification",
    "PathLists",
    "classify",
    "classify_paths",
    "parse_lists",
]

PUBLIC: typ.Final = "public"
PRIVATE: typ.Final = "private"
PENDING: typ.Final = "split-pending"


@dc.dataclass(frozen=True, slots=True)
class PathLists:
    """The three path lists that together classify every tracked path."""

    public: tuple[PathPattern, ...]
    private: tuple[PathPattern, ...]
    pending: tuple[PathPattern, ...]


def parse_lists(manifest: str, private: str, pending: str) -> PathLists:
    """Parse the three list files' texts into a ``PathLists``.

    Parameters
    ----------
    manifest : str
        The public-bound manifest's text.
    private : str
        The private list's text.
    pending : str
        The split-pending list's text.

    Returns
    -------
    PathLists
        The parsed lists.
    """
    return PathLists(
        parse_path_list(manifest), parse_path_list(private), parse_path_list(pending)
    )


def classify(path: str, lists: PathLists) -> tuple[str, ...]:
    r"""Return the names of every list *path* matches, in a fixed order.

    Parameters
    ----------
    path : str
        A repository-relative path.
    lists : PathLists
        The three classification lists.

    Returns
    -------
    tuple[str, ...]
        ``public``, ``private`` and ``split-pending``, for each list matched.

    Examples
    --------
    >>> lists = parse_lists("a.txt\n", "b.txt\n", "")
    >>> classify("a.txt", lists), classify("c.txt", lists)
    (('public',), ())
    """
    named = ((PUBLIC, lists.public), (PRIVATE, lists.private), (PENDING, lists.pending))
    return tuple(name for name, patterns in named if matches_any(path, patterns))


@dc.dataclass(frozen=True, slots=True)
class Classification:
    """How a set of tracked paths falls across the three lists."""

    public: list[str]
    unclassified: list[str]
    ambiguous: list[tuple[str, tuple[str, ...]]]
    counts: collections.Counter[str]


def classify_paths(paths: cabc.Iterable[str], lists: PathLists) -> Classification:
    """Classify *paths*, collecting the public-bound and the totality failures.

    Parameters
    ----------
    paths : Iterable[str]
        Repository-relative tracked paths.
    lists : PathLists
        The three classification lists.

    Returns
    -------
    Classification
        The public-bound paths, the paths matching no list or several, and the
        number of paths on each list.
    """
    result = Classification([], [], [], collections.Counter())
    for path in paths:
        names = classify(path, lists)
        result.counts.update(names)
        if PUBLIC in names:
            result.public.append(path)
        if not names:
            result.unclassified.append(path)
        elif len(names) > 1:
            result.ambiguous.append((path, names))
    return result
