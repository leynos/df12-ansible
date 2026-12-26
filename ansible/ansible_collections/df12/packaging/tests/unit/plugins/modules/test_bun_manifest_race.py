"""Judge a manifest by the read of it, not by an earlier look.

Each case makes a lookup answer "not there" for a file that the read then
finds broken, as when the file appears between the two.
"""

from __future__ import annotations

import os
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_common,
    bun_trust,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_manifest_state import (
    ManifestState,
    Unread,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.test_bun_global_trust import (
    _Bun,
    _run,
    _write_package,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.test_bun_trust_decision import (
    _collect_warnings,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_INSTALLED = "node_modules/tool/package.json"
_GLOBAL = "package.json"
_FAULTS = ["malformed", "unreadable"]


def _hide_from_lookup(monkeypatch: pytest.MonkeyPatch, hidden: Path) -> None:
    """Make ``os.stat`` answer that ``hidden`` is not there."""
    real_stat = os.stat

    def stat(path: object, *args: int, **kwargs: bool) -> os.stat_result:
        """Miss the one path."""
        if isinstance(path, str | Path) and Path(path) == hidden:
            raise FileNotFoundError(2, "No such file or directory", str(path))
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)


def _break(monkeypatch: pytest.MonkeyPatch, path: Path, fault: str) -> None:
    """Leave at ``path`` a file that is malformed or cannot be opened."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{")
    if fault == "malformed":
        return
    real_open = Path.open

    def refuse(self: Path, *args: str, **kwargs: str) -> object:
        """Refuse the one path."""
        if self == path:
            raise PermissionError(13, "Permission denied", str(self))
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", refuse)


@pytest.mark.parametrize("fault", _FAULTS)
@pytest.mark.parametrize("manifest", [_INSTALLED, _GLOBAL])
def test_a_broken_file_the_lookup_missed_is_unclear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, manifest: str, fault: str
) -> None:
    """The reader reports it, and ``decide`` asks for trust and names it.

    Parameters
    ----------
    tmp_path : Path
        The global directory.
    monkeypatch : pytest.MonkeyPatch
        Replaces the calls the case intercepts.
    manifest : str
        Which manifest is broken.
    fault : str
        How it is broken.
    """
    _write_package(tmp_path, {})
    path = tmp_path / manifest
    _break(monkeypatch, path, fault)
    _hide_from_lookup(monkeypatch, path)

    found = bun_common.read_manifest(path)
    verdict = bun_trust.decide(str(tmp_path), "tool")

    assert isinstance(found, Unread), found
    assert found.state is ManifestState.UNCLEAR, found
    assert verdict.decision.value == "could_not_tell", verdict
    assert [fault.path for fault in verdict.faults] == [path], verdict


class _BreakingBun(_Bun):
    """Install the package, then leave one manifest broken."""

    def __init__(self, global_dir: Path, broken: cabc.Callable[[], None]) -> None:
        """Remember how to break the file."""
        super().__init__(global_dir, {})
        self.broken = broken

    def __call__(
        self,
        module: object,
        cmd: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> tuple[int, str, str]:
        """Run the command, and break the file after an install."""
        result = super().__call__(module, cmd, env, cwd)
        if cmd[1] == "install":
            self.broken()
        return result


@pytest.mark.parametrize("fault", _FAULTS)
@pytest.mark.parametrize("manifest", [_INSTALLED, _GLOBAL])
def test_a_manifest_broken_by_the_install_is_warned_of(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, manifest: str, fault: str
) -> None:
    """After the install, trust is asked for and the path is named.

    A broken installed manifest then also fails the run, when its version is
    read back.

    Parameters
    ----------
    tmp_path : Path
        The global directory.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands and calls the case intercepts.
    manifest : str
        Which manifest is broken.
    fault : str
        How it is broken.
    """
    seen = _collect_warnings(monkeypatch)
    path = tmp_path / manifest
    bun = _BreakingBun(tmp_path, lambda: _break(monkeypatch, path, fault))
    _hide_from_lookup(monkeypatch, path)

    if manifest == _INSTALLED:
        with pytest.raises(AnsibleFailJsonError):
            _run(monkeypatch, bun)
    else:
        decision = _run(monkeypatch, bun)["trust_decision"]
        assert decision == "could_not_tell", decision

    commands = [cmd[1:3] for cmd in bun.calls]
    assert commands == [["install", "-g"], ["pm", "trust"]], bun.calls
    assert len(seen) == 1 and str(path) in seen[0], seen
