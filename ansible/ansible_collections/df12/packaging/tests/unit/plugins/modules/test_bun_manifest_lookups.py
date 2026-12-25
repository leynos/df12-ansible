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
    """Make ``os.stat`` of ``refused`` raise ``PermissionError``."""
    real_stat = os.stat

    def stat(path: object, *args: int, **kwargs: bool) -> os.stat_result:
        """Refuse the one path."""
        if isinstance(path, str | Path) and Path(path) == refused:
            raise PermissionError(13, "Permission denied", str(path))
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)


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
        _Lookup(_MANIFEST, "could_not_tell", _MANIFEST),
        _Lookup(_GYP, "could_not_tell", _GYP),
        _Lookup("package.json", "could_not_tell", "package.json"),
    ],
    ids=["binding-gyp-missing", "installed", "binding-gyp", "global"],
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
