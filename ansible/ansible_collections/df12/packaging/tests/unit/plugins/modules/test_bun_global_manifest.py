"""Hold the one reader of the global manifest, and what its callers do with it.

A manifest that cannot be read is reported by the reader, raised by the
callers that cannot go on without it, and left to ``bun pm trust`` by the trust
decision. A member that is absent or of another shape holds nothing.
"""

from __future__ import annotations

import pathlib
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


def test_planning_returns_a_malformed_global_manifest_as_unread(tmp_path: Path) -> None:
    """``plan`` cannot tell whether the package is trusted, and says why.

    Parameters
    ----------
    tmp_path : Path
        The global directory.
    """
    (tmp_path / "package.json").write_text("{")

    planned = bun_trust.plan(str(tmp_path), "tool", installs_first=False)

    assert isinstance(planned, Unread), planned
    cause = f"{tmp_path / 'package.json'} does not contain valid JSON"
    assert str(planned.cause).startswith(cause), planned


def test_deciding_on_a_malformed_global_manifest_does_not_raise(
    tmp_path: Path,
) -> None:
    """``decide`` asks for trust and names the file.

    Parameters
    ----------
    tmp_path : Path
        The global directory.
    """
    (tmp_path / "package.json").write_text("{")

    verdict = bun_trust.decide(str(tmp_path), "tool")

    assert verdict.decision.value == "could_not_tell", verdict
    faulted = [fault.path for fault in verdict.faults]
    assert faulted == [tmp_path / "package.json"], verdict


def test_a_failed_trust_carries_typed_fields() -> None:
    """The error says what failed, leaving the module result to the caller."""
    request = bun_trust.TrustRequest("tool", ["bun"], {}, "/global")

    with pytest.raises(bun_trust.TrustFailedError) as failure:
        bun_trust.run(request, lambda cmd, *, env, cwd: (2, "out", "err"))

    error = failure.value
    assert (error.name, error.rc, error.stdout, error.stderr, error.cmd) == (
        "tool",
        2,
        "out",
        "err",
        ["bun"],
    ), "the error lost a field"


@pytest.mark.parametrize("installs_first", [False, True])
@pytest.mark.parametrize("text", ["{}", "{", '{"trustedDependencies": ["tool"]}'])
def test_a_plan_opens_the_global_manifest_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    installs_first: bool,
) -> None:
    """One plan judges one reading of the file.

    Parameters
    ----------
    tmp_path : Path
        The global directory.
    monkeypatch : pytest.MonkeyPatch
        Counts the opening of files.
    text : str
        The global manifest's text.
    installs_first : bool
        Whether the run installs before it could trust.
    """
    manifest = tmp_path / "package.json"
    manifest.write_text(text)
    opened: list[Path] = []
    real_open = pathlib.Path.open

    def count(self: Path, *args: str, **kwargs: str) -> object:
        """Record the path and open it."""
        opened.append(self)
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "open", count)

    bun_trust.plan(str(tmp_path), "tool", installs_first=installs_first)

    assert opened.count(manifest) == 1, opened
