"""Shared fixtures for the Weave legacy-cleanup module tests.

The reporting tests and the filesystem tests exercise the same vectors and
sample content, so they share them here. Expected content stays a literal
instead of being derived from the production planner, which keeps both test
modules independent oracles for the module's observable contract.
"""

from __future__ import annotations

import dataclasses
import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

HISTORICAL = ["ts", "js", "md"]
ENROLLED = ["ts"]
REFUSED = ["md"]
MIXED = (
    "# operator-owned\n"
    "*.txt text eol=lf\n"
    "*.ts merge=weave\n"
    "*.js merge=weave\n"
    "*.js merge=weave\n"
    "*.md merge=weave\n"
    "*.js merge=weave-extra\n"
)
MIXED_AFTER = (
    "# operator-owned\n*.txt text eol=lf\n*.ts merge=weave\n*.js merge=weave-extra\n"
)
MIXED_BYTES = MIXED.encode()
MIXED_AFTER_BYTES = MIXED_AFTER.encode()


@dataclasses.dataclass(frozen=True, slots=True)
class Vectors:
    """The three extension vectors one cleanup run receives."""

    historical: tuple[str, ...] = tuple(HISTORICAL)
    enrolled: tuple[str, ...] = tuple(ENROLLED)
    refused: tuple[str, ...] = tuple(REFUSED)


DEFAULT_VECTORS = Vectors()


def cleanup_args(
    path: Path | str,
    *,
    vectors: Vectors = DEFAULT_VECTORS,
    check: bool = False,
    diff: bool = False,
) -> dict[str, object]:
    """Return module arguments for one cleanup run.

    Returns
    -------
    dict[str, object]
        Arguments for ``set_module_args``, including the check-mode and diff
        switches when requested.
    """
    args: dict[str, object] = {
        "path": str(path),
        "historical_extensions": list(vectors.historical),
        "enrolled_extensions": list(vectors.enrolled),
        "refused_extensions": list(vectors.refused),
    }
    if check:
        args["_ansible_check_mode"] = True
    if diff:
        args["_ansible_diff"] = True
    return args


def seed_attributes(path: Path, content: bytes = MIXED_BYTES) -> Path:
    """Write *content* to *path*, creating parent directories.

    Returns
    -------
    Path
        The same *path*, so a test can seed and use it in one expression.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path
