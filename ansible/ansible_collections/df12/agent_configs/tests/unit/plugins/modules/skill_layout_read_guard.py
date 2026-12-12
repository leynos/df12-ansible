"""Content-read guard for the skill layout observation tests.

A filesystem snapshot only proves the bytes did not change, so it cannot detect
a module that opens a marker, reads it unchanged, and never writes it. The guard
installed here makes such a read fail loudly instead, and the readers beside it
are the negative controls that prove the guard is armed. The guard covers the
``Path`` read methods and the ``builtins``, ``io`` and ``os`` open functions,
because a content read can bypass any single layer.
"""

from __future__ import annotations

import builtins
import io
import os
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    import pytest


def _current_builtin_open() -> cabc.Callable[..., io.BufferedIOBase]:
    """Return ``builtins.open`` as currently patched, without calling it.

    Resolving the attribute at call time is what makes the negative control
    exercise the guard; binding it at import time would hold the original.
    The reference is returned rather than called because PTH123 rejects a
    direct ``builtins.open`` call in this repository. The readers below open in
    binary mode, so the binary-stream type describes what they receive.

    Returns
    -------
    collections.abc.Callable
        The open function currently bound in ``builtins``.
    """
    return typ.cast("cabc.Callable[..., io.BufferedIOBase]", builtins.open)


def _current_io_open() -> cabc.Callable[..., io.BufferedIOBase]:
    """Return ``io.open`` as currently patched, without calling it.

    Returns
    -------
    collections.abc.Callable
        The open function currently bound in ``io``.
    """
    return typ.cast("cabc.Callable[..., io.BufferedIOBase]", io.open)


def read_with_builtin_open(marker: Path) -> bytes:
    """Read a marker through ``builtins.open``, closing the stream.

    Returns
    -------
    bytes
        The marker contents, unless the guard refuses the read first.
    """
    with _current_builtin_open()(marker, "rb") as stream:
        return stream.read()


def read_with_io_open(marker: Path) -> bytes:
    """Read a marker through ``io.open``, closing the stream.

    Returns
    -------
    bytes
        The marker contents, unless the guard refuses the read first.
    """
    with _current_io_open()(marker, "rb") as stream:
        return stream.read()


def read_with_directory_descriptor(marker: Path) -> int:
    """Open a marker by relative name beneath a descriptor for its directory.

    This is the read a descriptor-anchored implementation would perform, so the
    guard must resolve the relative name rather than compare path strings only.

    Returns
    -------
    int
        The descriptor of the opened marker, unless the guard refuses first.
    """
    descriptor = os.open(marker.parent, os.O_RDONLY)
    try:
        return os.open(marker.name, os.O_RDONLY, dir_fd=descriptor)
    finally:
        os.close(descriptor)


def _marker_path(path: object) -> Path | None:
    """Return the filesystem path named by a guarded open argument.

    Returns
    -------
    Path | None
        The candidate path, or ``None`` when the argument is not a path, such
        as an already-open descriptor.
    """
    match path:
        case str() | bytes() | os.PathLike():
            return Path(os.fsdecode(path))
        case _:
            return None


def _descriptor_directory(dir_fd: int) -> Path:
    """Return the directory an open descriptor refers to.

    Returns
    -------
    Path
        The directory the kernel reports for ``dir_fd``.
    """
    return Path(f"/proc/self/fd/{dir_fd}").readlink()


def _resolve_candidate(candidate: Path | None, dir_fd: object) -> Path | None:
    """Resolve a relative open candidate against its directory descriptor.

    Returns
    -------
    Path | None
        The candidate, made absolute when it was opened by relative name, or
        ``None`` when the argument was not a path.
    """
    if candidate is None or dir_fd is None:
        return candidate
    if candidate.is_absolute():
        return candidate
    return _descriptor_directory(typ.cast("int", dir_fd)) / candidate


def _guarded_open(
    refuse: cabc.Callable[[object, cabc.Mapping[str, object]], None],
    delegate: cabc.Callable[..., object],
) -> cabc.Callable[..., object]:
    """Wrap an open function so a guarded marker is refused before it runs.

    Returns
    -------
    collections.abc.Callable
        A wrapper with the delegate's calling convention.
    """

    def wrapper(path: object, *args: object, **kwargs: object) -> object:
        """Refuse a guarded marker, delegating every other path.

        Returns
        -------
        object
            Whatever the delegate returns for an unguarded path.
        """
        refuse(path, kwargs)
        return delegate(path, *args, **kwargs)

    return wrapper


def refuse_marker_reads(
    patch: pytest.MonkeyPatch, markers: cabc.Sequence[Path]
) -> list[Path]:
    """Refuse, and record, every attempt to read a marker's contents.

    Parameters
    ----------
    patch
        The patch context that uninstalls the guard when it exits.
    markers
        Marker paths whose contents must not be read.

    Returns
    -------
    list[Path]
        Markers whose contents were opened, in attempt order.
    """
    forbidden = {str(marker) for marker in markers}
    attempts: list[Path] = []

    def refuse(path: object, kwargs: cabc.Mapping[str, object]) -> None:
        """Refuse, and record, a content read of a guarded marker.

        Raises
        ------
        AssertionError
            When the guarded marker's contents are opened.
        """
        candidate = _resolve_candidate(_marker_path(path), kwargs.get("dir_fd"))
        if candidate is not None and str(candidate) in forbidden:
            attempts.append(candidate)
            msg = f"observation read the contents of {candidate}"
            raise AssertionError(msg)

    patch.setattr(Path, "open", _guarded_open(refuse, Path.open))
    patch.setattr(Path, "read_bytes", _guarded_open(refuse, Path.read_bytes))
    patch.setattr(Path, "read_text", _guarded_open(refuse, Path.read_text))
    patch.setattr(builtins, "open", _guarded_open(refuse, builtins.open))
    patch.setattr(io, "open", _guarded_open(refuse, io.open))
    patch.setattr(os, "open", _guarded_open(refuse, os.open))
    return attempts
