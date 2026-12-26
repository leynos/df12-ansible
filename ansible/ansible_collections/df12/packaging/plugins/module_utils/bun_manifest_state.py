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
    """Why a manifest gave nothing to judge."""

    NOT_INSTALLED = enum.auto()
    # Malformed or unreadable.
    UNCLEAR = enum.auto()
    WRONG_SHAPE = enum.auto()


@dataclasses.dataclass(frozen=True, slots=True)
class Unread:
    """A manifest that gave nothing to judge, and the path at fault."""

    state: ManifestState
    path: pathlib.Path
    # What to warn of; nothing for a manifest that is simply absent.
    problem: str | None = None
    # The error a caller that cannot go on raises.
    cause: str | None = None
