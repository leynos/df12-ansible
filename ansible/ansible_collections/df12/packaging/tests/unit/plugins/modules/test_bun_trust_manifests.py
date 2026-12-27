"""Say what an installed manifest holds, and what an unclear one leads to.

The trust decision reads one manifest. These tests cover what the reader finds,
what the module does with a manifest it cannot make out, and that deciding
leaves the disk as it was. Read failures are injected, because a mode does not
stop root.
"""

from __future__ import annotations

import contextlib
import json
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_common,
    bun_manifest_reads,
    bun_manifest_state,
    bun_trust,
    bun_trust_policy,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.test_bun_global_trust import (
    TRUST_CMD,
    _Bun,
    _run,
    _write_package,
)

_BROKEN = {"malformed": "{", "wrong-shape": "[]", "scripts-not-a-map": None}


def _spoil(manifest: Path, kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``manifest`` hold, or give on reading, what ``kind`` names."""
    if kind == "unreadable":
        real_open = Path.open

        def refuse(path: Path, *args: str, **kwargs: str) -> typ.IO[str]:
            """Refuse to open the one manifest."""
            if path == manifest:
                raise PermissionError(13, "Permission denied", str(path))
            return real_open(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", refuse)
        return
    text = _BROKEN[kind]
    manifest.write_text(
        json.dumps({"version": "1.0.0", "scripts": "x"}) if text is None else text
    )


class _SpoilingBun(_Bun):
    """Install a package whose manifest then cannot be made out."""

    def __init__(
        self, global_dir: Path, kind: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Remember how the installed manifest is to be spoilt."""
        super().__init__(global_dir, {})
        self.kind = kind
        self.monkeypatch = monkeypatch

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
            manifest = self.global_dir / "node_modules/tool/package.json"
            _spoil(manifest, self.kind, self.monkeypatch)
        return outcome


@pytest.mark.parametrize(
    ("kind", "version_reads"),
    [
        ("malformed", False),
        ("wrong-shape", True),
        ("scripts-not-a-map", True),
        ("unreadable", False),
    ],
)
def test_an_unclear_manifest_after_an_install_asks_for_trust(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    version_reads: bool,
) -> None:
    """What cannot be told is left to ``bun pm trust``.

    A manifest that does not decode then fails the module, which reads the
    installed version from it to report the result.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    kind : str
        How the manifest is spoilt.
    version_reads : bool
        Whether the module can still read the installed version.
    """
    bun = _SpoilingBun(tmp_path, kind, monkeypatch)
    outcome = (
        contextlib.nullcontext()
        if version_reads
        else pytest.raises(AnsibleFailJsonError)
    )

    with outcome:
        _run(monkeypatch, bun)

    assert bun.calls[-1] == TRUST_CMD, "trust was not asked for"


@pytest.mark.parametrize("kind", ["malformed", "unreadable"])
def test_an_installed_manifest_that_cannot_be_read_fails_the_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """The version cannot be read either, so nothing is decided or run.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    kind : str
        How the manifest is spoilt.
    """
    manifest = _write_package(tmp_path, {}) / "package.json"
    _spoil(manifest, kind, monkeypatch)
    bun = _Bun(tmp_path, {})

    with pytest.raises(AnsibleFailJsonError) as failure:
        _run(monkeypatch, bun)

    assert str(manifest) in str(failure.value), "the manifest is not named"
    assert not bun.calls, "a command ran"


def test_an_installed_manifest_of_the_wrong_shape_is_installed_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It names no version, so the package is installed and then decided.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    """
    (_write_package(tmp_path, {}) / "package.json").write_text("[]")
    bun = _Bun(tmp_path, {})

    _run(monkeypatch, bun)

    assert [cmd[1] for cmd in bun.calls] == ["install"], "the wrong commands ran"


def test_the_reader_tells_apart_what_it_found(tmp_path: Path) -> None:
    """Scripts, nothing installed and unclear are three answers.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    """
    absent = bun_manifest_reads.read_installed_scripts(str(tmp_path), "tool")
    package = _write_package(tmp_path, {"scripts": {"install": "true"}})
    (package / "binding.gyp").write_text("{}")
    found = bun_manifest_reads.read_installed_scripts(str(tmp_path), "tool")
    (package / "package.json").write_text("{")
    unclear = bun_manifest_reads.read_installed_scripts(str(tmp_path), "tool")

    assert isinstance(absent, bun_manifest_state.Unread), absent
    assert absent.state is bun_manifest_state.ManifestState.NOT_INSTALLED, (
        "nothing is there"
    )
    assert found == bun_trust_policy.InstalledScripts({"install": "true"}, True), (
        "the scripts were not read"
    )
    assert isinstance(unclear, bun_manifest_state.Unread), unclear
    assert unclear.state is bun_manifest_state.ManifestState.UNCLEAR, (
        "it does not decode"
    )


@pytest.mark.parametrize("check", [False, True], ids=["normal", "check"])
def test_deciding_changes_nothing_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check: bool
) -> None:
    """Reading a manifest, to any answer, writes and removes nothing.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    check : bool
        Whether the module runs in check mode.
    """
    _write_package(tmp_path, {})

    def snapshot() -> dict[str, tuple[int, int]]:
        """Return the size and change time of everything in the directory."""
        return {
            str(path): (path.stat().st_size, path.stat().st_mtime_ns)
            for path in tmp_path.rglob("*")
        }

    before = snapshot()
    bun = _Bun(tmp_path, {})

    _run(monkeypatch, bun, _ansible_check_mode=check)
    manifest = bun_common.read_global_manifest(tmp_path)
    bun_trust.plan(str(tmp_path), "absent", manifest, installs_first=False)

    assert snapshot() == before, "deciding touched the disk"
    assert not bun.calls, "a command ran"
