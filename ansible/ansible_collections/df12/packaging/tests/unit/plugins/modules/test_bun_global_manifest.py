"""Hold the one reader of the global manifest, and what its callers do with it.

A manifest that cannot be read is reported by the reader, raised by the
callers that cannot go on without it, and left to ``bun pm trust`` by the trust
decision. A member that is absent or of another shape holds nothing.
"""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_common,
    bun_trust,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_manifest_state import (
    ManifestState,
    Unread,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, ManifestState.NOT_INSTALLED),
        ("{", ManifestState.UNCLEAR),
        ("[]", ManifestState.WRONG_SHAPE),
        ("null", ManifestState.WRONG_SHAPE),
    ],
)
def test_the_reader_reports_and_never_raises(
    tmp_path: Path, text: str | None, expected: ManifestState
) -> None:
    """Every failure comes back as a state.

    Parameters
    ----------
    tmp_path : Path
        The global directory.
    text : str | None
        The manifest's text, or ``None`` for no file.
    expected : ManifestState
        The state to report.
    """
    if text is not None:
        (tmp_path / "package.json").write_text(text)

    found = bun_common.read_global_manifest(tmp_path)

    assert isinstance(found, Unread), found
    assert found.state is expected, text


def test_planning_raises_on_a_malformed_global_manifest(tmp_path: Path) -> None:
    """``plan`` cannot tell whether the package is trusted without it.

    Parameters
    ----------
    tmp_path : Path
        The global directory.
    """
    (tmp_path / "package.json").write_text("{")

    with pytest.raises(ValueError, match="does not contain valid JSON") as failure:
        bun_trust.plan(str(tmp_path), "tool", installs_first=False)

    assert str(tmp_path / "package.json") in str(failure.value), "no path"


def test_deciding_on_a_malformed_global_manifest_does_not_raise(
    tmp_path: Path,
) -> None:
    """``decide`` asks for trust and warns.

    Parameters
    ----------
    tmp_path : Path
        The global directory.
    """
    (tmp_path / "package.json").write_text("{")

    verdict = bun_trust.decide(str(tmp_path), "tool")

    assert verdict.decision.value == "could_not_tell", verdict
    assert verdict.warning is not None, "nothing was warned of"
    assert str(tmp_path / "package.json") in verdict.warning, verdict.warning
