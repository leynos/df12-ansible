"""Count the ``prepare`` scripts only for a package Bun built from source.

Bun runs them for a git resolution, so where the recorded target came from
decides whether there is anything to trust.
"""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.packaging.tests.unit.plugins.modules.test_bun_global_trust import (
    _Bun,
    _run,
    _trusts_for_prepare,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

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


@pytest.mark.parametrize("script", ["preprepare", "prepare", "postprepare"])
def test_every_prepare_script_counts_for_a_git_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str
) -> None:
    """Bun builds a git package from source by its prepare scripts.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    script : str
        The one script the package declares.
    """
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
    """The recorded target decides, and trust is kept when it cannot.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    target : str | None
        The target recorded in the global manifest.
    expected : bool
        The answer the case must give.
    """
    assert _trusts_for_prepare(tmp_path, monkeypatch, target) is expected, (
        f"wrong decision for {target!r}"
    )


def test_a_tarball_spec_is_not_trusted_for_its_prepare_scripts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Giving a ``spec`` does not by itself make Bun build from source.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    """
    bun = _Bun(tmp_path, {"scripts": {"prepare": "true"}})

    _run(monkeypatch, bun, spec="https://example.com/tool-1.0.0.tgz")

    assert [cmd[1] for cmd in bun.calls] == ["install"], "trust ran for nothing"
