"""Say why a Bun manifest gave nothing to judge.

These values are shared by the readers and by the trust policy.
"""

from __future__ import annotations

import dataclasses
import enum
import typing as typ

if typ.TYPE_CHECKING:
    import pathlib


class ManifestState(enum.Enum):
    """Why a manifest gave nothing to judge.

    Attributes
    ----------
    NOT_INSTALLED : ManifestState
        The path leads to no file.
    UNCLEAR : ManifestState
        The file is malformed or cannot be read.
    WRONG_SHAPE : ManifestState
        It decodes, but not to the objects expected.
    """

    NOT_INSTALLED = enum.auto()
    UNCLEAR = enum.auto()
    WRONG_SHAPE = enum.auto()


@dataclasses.dataclass(frozen=True, slots=True)
class Unread:
    """A manifest that gave nothing to judge, and the path at fault.

    ``problem`` words a warning and ``cause`` stops a plan; they are set apart.
    Both are set for a file that cannot be read or decoded (``UNCLEAR``).
    ``problem`` alone is set for ``WRONG_SHAPE``, and for a ``binding.gyp``
    that cannot be looked up (``UNCLEAR``). ``cause`` alone is set for a path
    that runs through a file (``NOT_INSTALLED``). Neither is set for an absent
    manifest.

    Attributes
    ----------
    state : ManifestState
        Why there is nothing to judge.
    path : pathlib.Path
        The path at fault.
    problem : str | None
        What to warn of, without the file's contents.
    cause : str | None
        The error text for a caller that cannot go on.
    """

    state: ManifestState
    path: pathlib.Path
    problem: str | None = None
    cause: str | None = None
