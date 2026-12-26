"""Say what the module reports about its trust decision.

The result names why trust was or was not asked for, and a manifest that could
not be made out is warned about, by path and fault and never by content.
"""

from __future__ import annotations

import contextlib
import json
import typing as typ

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.test_bun_global_trust import (
    _Bun,
    _run,
    _write_package,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

_SCRIPTED: dict[str, object] = {"scripts": {"postinstall": "true"}}
_MARKER = "do-not-repeat-me"
_MODES = pytest.mark.parametrize("check", [False, True], ids=["normal", "check"])


def _collect_warnings(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Collect what the module warns of."""
    seen: list[str] = []
    monkeypatch.setattr(
        basic.AnsibleModule, "warn", lambda self, message: seen.append(message)
    )
    return seen


@pytest.fixture
def warnings(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Collect what the module warns of."""
    return _collect_warnings(monkeypatch)


class _Installed(typ.NamedTuple):
    """An installed package and the decision expected for it."""

    manifest: dict[str, object]
    trusted: bool
    expected: str


@_MODES
@pytest.mark.parametrize(
    "case",
    [
        _Installed(_SCRIPTED, True, "already_trusted"),
        _Installed({}, False, "no_scripts"),
        _Installed(_SCRIPTED, False, "has_scripts"),
        _Installed({"scripts": "postinstall"}, False, "could_not_tell"),
    ],
    ids=["already-trusted", "no-scripts", "has-scripts", "could-not-tell"],
)
def test_an_installed_package_reports_why(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: _Installed,
    check: bool,
) -> None:
    """The unchanged, check and applied results all name the decision.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    case : _Installed
        The arrangement and what it must lead to.
    check : bool
        Whether the module runs in check mode.
    """
    _write_package(tmp_path, case.manifest)
    if case.trusted:
        (tmp_path / "package.json").write_text(
            json.dumps({"trustedDependencies": ["tool"]})
        )
    bun = _Bun(tmp_path, case.manifest)

    result = _run(monkeypatch, bun, _ansible_check_mode=check)

    assert result["trust_decision"] == case.expected, result


@pytest.mark.parametrize(
    "case",
    [
        (_SCRIPTED, True, "decided_after_install"),
        ({}, True, "decided_after_install"),
        (_SCRIPTED, False, "has_scripts"),
        ({}, False, "no_scripts"),
    ],
)
def test_an_install_decides_once_it_has_written_the_package(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[dict[str, object], bool, str],
) -> None:
    """Check mode does not guess; a real run reports what it found.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    case : tuple[dict[str, object], bool, str]
        The arrangement and what it must lead to.
    """
    manifest, check, expected = case
    bun = _Bun(tmp_path, manifest)

    result = _run(monkeypatch, bun, _ansible_check_mode=check)

    assert result["trust_decision"] == expected, result


@_MODES
def test_no_decision_is_reported_when_trust_is_not_requested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check: bool
) -> None:
    """The field belongs to a requested trust step.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    check : bool
        Whether the module runs in check mode.
    """
    _write_package(tmp_path, _SCRIPTED)
    bun = _Bun(tmp_path, _SCRIPTED)

    result = _run(monkeypatch, bun, trust_postinstall=False, _ansible_check_mode=check)

    assert "trust_decision" not in result, result


class _Shape(typ.NamedTuple):
    """Manifests, one of the wrong shape, and which one that is."""

    installed: dict[str, object]
    recorded: dict[str, object] | None
    fault: str


@_MODES
@pytest.mark.parametrize(
    "case",
    [
        _Shape({"scripts": _MARKER}, None, "node_modules/tool/package.json"),
        _Shape({}, {"dependencies": [_MARKER]}, "package.json"),
    ],
    ids=["installed", "global"],
)
def test_a_manifest_of_the_wrong_shape_is_warned_of_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: _Shape,
    check: bool,
) -> None:
    """The path and the fault are named, and nothing that the file holds.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    case : _Shape
        The arrangement and what it must lead to.
    check : bool
        Whether the module runs in check mode.
    """
    seen = _collect_warnings(monkeypatch)
    _write_package(tmp_path, case.installed)
    if case.recorded is not None:
        (tmp_path / "package.json").write_text(json.dumps(case.recorded))
    bun = _Bun(tmp_path, case.installed)

    _run(monkeypatch, bun, _ansible_check_mode=check)

    named = f"{tmp_path / case.fault} does not have the expected shape"
    assert len(seen) == 1, seen
    assert named in seen[0], "the path or the fault is missing"
    assert _MARKER not in seen[0], "the contents were repeated"


def test_a_warning_does_not_make_a_repeated_run_report_a_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, warnings: list[str]
) -> None:
    """Warning of a manifest changes nothing.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    warnings : list[str]
        What the module warned of.
    """
    _write_package(tmp_path, {})
    (tmp_path / "package.json").write_text('{"dependencies": []}')
    bun = _Bun(tmp_path, {})

    results = [_run(monkeypatch, bun) for _ in range(2)]

    assert [result["changed"] for result in results] == [False, False], results
    assert len(warnings) == 2, "each run warns once"


class _SpoilingBun(_Bun):
    """Leave one manifest undecodable after the install."""

    def __init__(self, global_dir: Path, spoilt: str) -> None:
        """Remember which manifest to spoil."""
        super().__init__(global_dir, {})
        self.spoilt = spoilt

    def __call__(
        self,
        module: object,
        cmd: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> tuple[int, str, str]:
        """Spoil the manifest once the install has written it."""
        outcome = super().__call__(module, cmd, env, cwd)
        if cmd[1] == "install":
            (self.global_dir / self.spoilt).write_text("{" + _MARKER)
        return outcome


@pytest.mark.parametrize("spoilt", ["package.json", "node_modules/tool/package.json"])
def test_an_unclear_manifest_is_warned_of_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    warnings: list[str],
    spoilt: str,
) -> None:
    """A manifest that does not decode is named, without its contents.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    warnings : list[str]
        What the module warned of.
    spoilt : str
        The manifest, relative to the global directory, that the install spoils.
    """
    bun = _SpoilingBun(tmp_path, spoilt)

    # A spoilt installed manifest then fails the read of its version.
    outcome = (
        contextlib.nullcontext()
        if spoilt == "package.json"
        else pytest.raises(AnsibleFailJsonError)
    )
    with outcome:
        _run(monkeypatch, bun)

    assert len(warnings) == 1, warnings
    named = f"{tmp_path / spoilt} could not be read or is not valid JSON"
    assert named in warnings[0], "the path or the fault is missing"
    assert _MARKER not in warnings[0], "the contents were repeated"


@_MODES
def test_an_absent_manifest_is_not_warned_of(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    warnings: list[str],
    check: bool,
) -> None:
    """Nothing is wrong with a file that is not there yet.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    warnings : list[str]
        What the module warned of.
    check : bool
        Whether the module runs in check mode.
    """
    _run(monkeypatch, _Bun(tmp_path, {}), _ansible_check_mode=check)

    assert not warnings, warnings
