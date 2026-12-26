"""Check that this collection's ``bun_global`` shares the trust decision."""

from __future__ import annotations

import contextlib
import json
import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import bun_global_state
from ansible_collections.df12.agent_configs.plugins.modules import bun_global
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    run_module,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

BUN = "/usr/bin/bun"


def _refuse_to_open(manifest: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Inject a read failure; a mode would not stop root."""
    real_open = type(manifest).open

    def refuse(path: Path, *args: str, **kwargs: str) -> typ.IO[str]:
        """Refuse to open the one manifest."""
        if path == manifest:
            raise PermissionError(13, "Permission denied", str(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(type(manifest), "open", refuse)


def test_a_package_without_install_scripts_needs_no_trust(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing runs and nothing changes.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    """
    package = tmp_path / "node_modules/tool"
    package.mkdir(parents=True)
    (package / "package.json").write_text(
        json.dumps({"name": "tool", "version": "1.0.0"})
    )
    monkeypatch.setattr(
        bun_global_state._bun_common,
        "resolve_binary",
        lambda value: pytest.fail("unexpected lookup"),
    )

    result = run_module(
        bun_global,
        {"name": "tool", "global_dir": str(tmp_path), "trust_postinstall": True},
    )

    assert result["changed"] is False, "an idle package reported a change"


@pytest.mark.parametrize(
    ("kind", "version_reads"), [("{", False), ("[]", True), ("unreadable", False)]
)
def test_an_unclear_manifest_after_an_install_asks_for_trust(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    version_reads: bool,
) -> None:
    """What cannot be told is left to ``bun pm trust``.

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
    manifest = tmp_path / "node_modules/tool/package.json"
    calls: list[str] = []

    def bun(
        module: object, cmd: list[str], env: object = None, cwd: object = None
    ) -> tuple[int, str, str]:
        """Install a manifest that cannot then be made out."""
        calls.append(cmd[1])
        if cmd[1] == "install":
            manifest.parent.mkdir(parents=True)
            manifest.write_text("{}" if kind == "unreadable" else kind)
            if kind == "unreadable":
                _refuse_to_open(manifest, monkeypatch)
        return 0, "", ""

    monkeypatch.setattr(
        bun_global_state._bun_common, "resolve_binary", lambda value: BUN
    )
    monkeypatch.setattr(bun_global_state._bun_common, "run", bun)

    # A manifest that does not decode fails the module afterwards, when the
    # installed version is read for the result.
    outcome = (
        contextlib.nullcontext()
        if version_reads
        else pytest.raises(AnsibleFailJsonError)
    )
    with outcome:
        run_module(
            bun_global,
            {"name": "tool", "global_dir": str(tmp_path), "trust_postinstall": True},
        )

    assert calls == ["install", "pm"], "trust was not asked for"


@pytest.mark.parametrize("kind", ["{", "unreadable"])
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
    manifest = tmp_path / "node_modules/tool/package.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}" if kind == "unreadable" else kind)
    if kind == "unreadable":
        _refuse_to_open(manifest, monkeypatch)
    monkeypatch.setattr(
        bun_global_state._bun_common,
        "resolve_binary",
        lambda value: pytest.fail("unexpected lookup"),
    )

    with pytest.raises(AnsibleFailJsonError) as failure:
        run_module(
            bun_global,
            {"name": "tool", "global_dir": str(tmp_path), "trust_postinstall": True},
        )

    assert str(manifest) in str(failure.value), "the manifest is not named"
