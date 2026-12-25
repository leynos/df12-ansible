"""Decide when ``trust_postinstall`` has anything to trust.

Bun records a package as trusted only when it has a script to run, so a package
without one would be "trusted" again on every run. These tests build a real
global directory and replace only the Bun commands.
"""

from __future__ import annotations

import json
import typing as typ

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import bun_common
from ansible_collections.df12.packaging.plugins.modules import bun_global
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    run_module,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

BUN = "/usr/bin/bun"
TRUST_CMD = [BUN, "pm", "trust", "tool"]
NO_SCRIPTS: tuple[dict[str, object], ...] = (
    {},
    {"scripts": {}},
    {"scripts": {"test": "true", "build": "true"}},
    # Bun takes an empty value for no script at all.
    {"scripts": {"preinstall": "", "install": "", "postinstall": ""}},
)
# What Bun records for a dependency, and whether it runs ``prepare`` for it.
BUILT_FROM_SOURCE = (
    "git+https://example.com/tool",
    "git+ssh://git@example.com/tool.git",
    "git://example.com/tool",
    "ssh://git@example.com/tool.git",
    "git@example.com:org/tool.git",
    "github:org/tool",
    "gitlab:org/tool",
    "org/tool#main",
    "https://github.com/org/tool",
    "npm:other@github:org/tool",
)
PUBLISHED = (
    "^1.0.0",
    "1.0.0",
    "latest",
    "npm:other@^1.0.0",
    "npm:@scope/other",
    "https://example.com/tool-1.0.0.tgz",
    "https://example.com/download/tool",
    "https://github.com/org/tool/tarball/main",
    "https://github.com/org/tool/releases/latest",
    "https://gitlab.com/org/tool/-/archive/main/tool.tar.gz",
    "https://github.com/org/tool/releases/download/v1/tool.tgz",
    "file:../tool",
    "./tool-1.0.0.tgz",
    "/srv/tool",
    "link:tool",
)
# Without a recorded target there is nothing to tell from.
UNTOLD: tuple[str | None, ...] = (None,)


class _Bun:
    """Stand in for the Bun commands, installing the given manifest."""

    def __init__(self, global_dir: Path, manifest: dict[str, object]) -> None:
        """Remember where to install and what the package declares."""
        self.global_dir = global_dir
        self.manifest = manifest
        self.calls: list[list[str]] = []

    def __call__(
        self,
        module: object,
        cmd: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> tuple[int, str, str]:
        """Record the command; an install writes the package."""
        self.calls.append(cmd)
        if cmd[1] == "install":
            _write_package(self.global_dir, self.manifest)
            target = cmd[-1] if "://" in cmd[-1] else "^1.0.0"
            _record_target(self.global_dir, target)
        return 0, "", ""


def _write_package(global_dir: Path, manifest: dict[str, object]) -> Path:
    """Write ``tool`` under ``global_dir`` and return its directory."""
    package = global_dir / "node_modules/tool"
    package.mkdir(parents=True, exist_ok=True)
    (package / "package.json").write_text(
        json.dumps({"name": "tool", "version": "1.0.0", **manifest})
    )
    return package


def _record_target(global_dir: Path, target: str) -> None:
    """Record ``tool`` in the global manifest as Bun does."""
    (global_dir / "package.json").write_text(
        json.dumps({"dependencies": {"tool": target}})
    )


def _run(
    monkeypatch: pytest.MonkeyPatch,
    bun: _Bun,
    **args: object,
) -> dict[str, typ.Any]:
    """Run ``bun_global`` for ``tool`` with trust requested."""
    monkeypatch.setattr(bun_common, "resolve_binary", lambda value: BUN)
    monkeypatch.setattr(bun_common, "run", bun)
    return run_module(
        bun_global,
        {
            "name": "tool",
            "global_dir": str(bun.global_dir),
            "trust_postinstall": True,
            **args,
        },
    )


@pytest.mark.parametrize("check", [False, True], ids=["normal", "check"])
@pytest.mark.parametrize("manifest", NO_SCRIPTS)
def test_a_package_without_install_scripts_needs_no_trust(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    manifest: dict[str, object],
    check: bool,
) -> None:
    """No command runs and no change is reported, however often it is applied."""
    _write_package(tmp_path, manifest)
    bun = _Bun(tmp_path, manifest)

    result = _run(monkeypatch, bun, _ansible_check_mode=check)

    assert result["changed"] is False, "an idle package reported a change"
    assert "trust_cmd" not in result, "trust was planned for nothing"
    assert not bun.calls, "a command ran"


@pytest.mark.parametrize("check", [False, True], ids=["normal", "check"])
@pytest.mark.parametrize(
    "manifest",
    [
        {"scripts": {"preinstall": "true"}},
        {"scripts": {"install": "true"}},
        {"scripts": {"postinstall": "true"}},
        # Not an object, so it cannot be told that there is nothing to run.
        {"scripts": "postinstall"},
    ],
)
def test_a_package_with_install_scripts_is_trusted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    manifest: dict[str, object],
    check: bool,
) -> None:
    """Trust is planned in check mode and run once otherwise."""
    _write_package(tmp_path, manifest)
    bun = _Bun(tmp_path, manifest)

    result = _run(monkeypatch, bun, _ansible_check_mode=check)

    assert result["changed"] is True, "untrusted scripts were left"
    assert result["trust_cmd"] == TRUST_CMD, "the trust command differs"
    assert bun.calls == ([] if check else [TRUST_CMD]), "the wrong commands ran"


def test_a_trusted_package_is_not_trusted_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recorded trust satisfies a package with scripts."""
    manifest: dict[str, object] = {"scripts": {"postinstall": "true"}}
    _write_package(tmp_path, manifest)
    (tmp_path / "package.json").write_text(
        json.dumps({"trustedDependencies": ["tool"]})
    )
    bun = _Bun(tmp_path, manifest)

    result = _run(monkeypatch, bun)

    assert result["changed"] is False, "a trusted package changed"
    assert not bun.calls, "a command ran"


def test_a_native_addon_without_a_script_is_still_trusted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bun gives a ``binding.gyp`` package an implicit install script."""
    (_write_package(tmp_path, {}) / "binding.gyp").write_text("{}")
    bun = _Bun(tmp_path, {})

    _run(monkeypatch, bun)

    assert bun.calls == [TRUST_CMD], "a native addon was left unbuilt"


def _trusts_for_prepare(
    global_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: str | None,
    script: str = "prepare",
) -> bool:
    """Request ``tool`` by name alone, installed from ``target``."""
    manifest: dict[str, object] = {"scripts": {script: "true"}}
    _write_package(global_dir, manifest)
    if target is not None:
        _record_target(global_dir, target)
    bun = _Bun(global_dir, manifest)

    _run(monkeypatch, bun)

    assert bun.calls in ([], [TRUST_CMD]), "an unexpected command ran"
    return bool(bun.calls)


@pytest.mark.parametrize("script", ["preprepare", "prepare", "postprepare"])
def test_every_prepare_script_counts_for_a_git_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str
) -> None:
    """Bun builds a git package from source by its prepare scripts."""
    assert _trusts_for_prepare(tmp_path, monkeypatch, "github:org/tool", script), (
        "the source build was not trusted"
    )


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        *((target, True) for target in (*BUILT_FROM_SOURCE, *UNTOLD)),
        *((target, False) for target in PUBLISHED),
    ],
)
def test_prepare_scripts_count_by_where_the_package_came_from(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: str | None,
    expected: bool,
) -> None:
    """The recorded target decides, and trust is kept when it cannot."""
    assert _trusts_for_prepare(tmp_path, monkeypatch, target) is expected, (
        f"wrong decision for {target!r}"
    )


def test_a_tarball_spec_is_not_trusted_for_its_prepare_scripts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Giving a ``spec`` does not by itself make Bun build from source."""
    bun = _Bun(tmp_path, {"scripts": {"prepare": "true"}})

    _run(monkeypatch, bun, spec="https://example.com/tool-1.0.0.tgz")

    assert [cmd[1] for cmd in bun.calls] == ["install"], "trust ran for nothing"


@pytest.mark.parametrize(
    ("manifest", "trusts"),
    [({}, False), ({"scripts": {"postinstall": "true"}}, True)],
    ids=["without-scripts", "with-postinstall"],
)
def test_a_new_install_is_trusted_only_if_it_brought_a_script(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    manifest: dict[str, object],
    trusts: bool,
) -> None:
    """The manifest that decides is the one the install has just written."""
    bun = _Bun(tmp_path, manifest)

    result = _run(monkeypatch, bun)

    assert result["changed"] is True, "an install is a change"
    assert [cmd[1] for cmd in bun.calls] == ["install", *(["pm"] * trusts)], (
        "the wrong commands ran"
    )
    assert ("trust_cmd" in result) is trusts, "the report disagrees with the commands"


def test_check_mode_plans_trust_for_a_package_not_yet_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before the install there is no manifest to clear the package with."""
    bun = _Bun(tmp_path, {})

    result = _run(monkeypatch, bun, _ansible_check_mode=True)

    assert result["trust_cmd"] == TRUST_CMD, "possible trust was not reported"
    assert not bun.calls, "check mode ran a command"


def test_a_batch_entry_without_scripts_reports_no_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The batch form used by the node packages role decides the same way."""
    _write_package(tmp_path, {})
    bun = _Bun(tmp_path, {})
    monkeypatch.setattr(bun_common, "resolve_binary", lambda value: BUN)
    monkeypatch.setattr(bun_common, "run", bun)

    result = run_module(
        bun_global,
        {
            "global_dir": str(tmp_path),
            "packages": [{"name": "tool", "trust_postinstall": True}],
        },
    )

    assert result["changed"] is False, "the batch reported a change"
    assert not bun.calls, "a command ran"
