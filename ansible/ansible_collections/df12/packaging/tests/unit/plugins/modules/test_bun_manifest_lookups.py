"""Tell a manifest that is absent from one that cannot be looked up.

``os.stat`` is the call refused here, so that the tests mean the same on every
Python: ``Path.exists`` raises for a refusal on 3.12 and answers ``False`` on
3.14.
"""

from __future__ import annotations

import os
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import bun_trust
from ansible_collections.df12.packaging.plugins.module_utils.bun_manifest_state import (
    Unread,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.test_bun_global_trust import (
    _Bun,
    _run,
    _write_package,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.test_bun_trust_decision import (
    _collect_warnings,
)

_MANIFEST = "node_modules/tool/package.json"
_GYP = "node_modules/tool/binding.gyp"


def refuse_lookup(monkeypatch: pytest.MonkeyPatch, refused: Path) -> None:
    """Refuse ``refused`` to ``os.stat`` and to opening, as a filesystem would."""
    real_stat = os.stat
    real_open = Path.open

    def stat(path: object, *args: int, **kwargs: bool) -> os.stat_result:
        """Refuse the one path."""
        if isinstance(path, str | Path) and Path(path) == refused:
            raise PermissionError(13, "Permission denied", str(path))
        return real_stat(path, *args, **kwargs)

    def open_path(self: Path, *args: str, **kwargs: str) -> object:
        """Refuse the one path."""
        if self == refused:
            raise PermissionError(13, "Permission denied", str(self))
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    monkeypatch.setattr(Path, "open", open_path)


class _Lookup(typ.NamedTuple):
    """A refused lookup, and what the module then says."""

    refused: str | None
    decision: str
    warned: str | None


@pytest.mark.parametrize("check", [False, True], ids=["normal", "check"])
@pytest.mark.parametrize(
    "case",
    [
        _Lookup(None, "no_scripts", None),
        _Lookup(_GYP, "could_not_tell", _GYP),
    ],
    ids=["binding-gyp-missing", "binding-gyp"],
)
def test_a_refused_lookup_is_not_taken_for_absence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: _Lookup,
    check: bool,
) -> None:
    """Trust is asked for, and the warning names the path that was refused.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    case : _Lookup
        The arrangement and what it must lead to.
    check : bool
        Whether the module runs in check mode.
    """
    seen = _collect_warnings(monkeypatch)
    _write_package(tmp_path, {})
    (tmp_path / "package.json").write_text("{}")
    if case.refused is not None:
        refuse_lookup(monkeypatch, tmp_path / case.refused)

    result = _run(monkeypatch, _Bun(tmp_path, {}), _ansible_check_mode=check)

    assert result["trust_decision"] == case.decision, result
    expected: list[str] = []
    if case.warned is not None:
        path = tmp_path / case.warned
        expected = [f"Bun manifest not understood: {path} could not be looked up"]
    assert seen == expected, "the warning differs"


@pytest.mark.parametrize("manifest", [_MANIFEST, "package.json"])
def test_a_refused_manifest_is_asked_of_bun(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, manifest: str
) -> None:
    """The trust decision asks for trust and says the lookup was refused.

    A run also reads these files for the version and the target, and fails
    there, so this is held at the trust decision.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the calls the case intercepts.
    manifest : str
        Which manifest is refused.
    """
    _write_package(tmp_path, {})
    (tmp_path / "package.json").write_text("{}")
    refuse_lookup(monkeypatch, tmp_path / manifest)

    decided = bun_trust.decide(str(tmp_path), "tool")

    assert decided.decision.value == "could_not_tell", decided
    problems = [fault.problem for fault in decided.faults]
    assert problems == ["could not be looked up"], decided


def test_a_refused_global_manifest_is_unread_to_the_planner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``plan`` returns why it cannot tell whether the package is trusted.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the calls the case intercepts.
    """
    refuse_lookup(monkeypatch, tmp_path / "package.json")

    planned = bun_trust.plan(str(tmp_path), "tool", installs_first=False)

    assert isinstance(planned, Unread), planned
    assert str(tmp_path / "package.json") in str(planned.cause), planned


@pytest.mark.parametrize("check", [False, True], ids=["normal", "check"])
def test_a_missing_installed_manifest_is_not_warned_of(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check: bool
) -> None:
    """A package still to be installed is decided later, without complaint.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    check : bool
        Whether the module runs in check mode.
    """
    seen = _collect_warnings(monkeypatch)

    result = _run(monkeypatch, _Bun(tmp_path, {}), _ansible_check_mode=check)

    expected = "decided_after_install" if check else "no_scripts"
    assert result["trust_decision"] == expected, result
    assert not seen, seen
