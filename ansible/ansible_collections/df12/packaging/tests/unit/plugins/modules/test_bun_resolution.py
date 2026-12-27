"""Hold the reading of a recorded target to what Bun 1.4.3 does with it.

Each row was observed from ``bun add`` 1.4.3 with every request refused at a
dead proxy and ``git`` replaced by a stub: a git resolution clones or names a
``github:`` resolution, and a tarball downloads the target as written. The
rules are in ``src/install/dependency.rs`` (lines 791 to 1040) and, per host,
in ``src/install/hosted_git_info.rs`` (lines 1005 to 1340).
"""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.packaging.tests.unit.plugins.modules.test_bun_global_trust import (
    TRUST_CMD,
    _Bun,
    _record_target,
    _run,
    _trusts_for_prepare,
    _write_package,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

GIT = (
    # GitLab: any path with a group and a project, whatever it ends in.
    "https://gitlab.com/group/sub/tool",
    "https://gitlab.com/group/tool.git",
    "https://gitlab.com/group/tool.tar.gz",
    "https://www.gitlab.com/group/tool",
    "gitlab:group/tool",
    # GitHub.
    "https://github.com/org/tool",
    "https://github.com/org/tool.git#v1",
    "https://github.com/org/tool/tree/main",
    "https://www.github.com/org/tool",
    "github:org/tool",
    "github:org/tool.tgz",
    # Bitbucket, gist and sourcehut.
    "https://bitbucket.org/org/tool",
    "https://bitbucket.org/org/tool/src/main",
    "https://bitbucket.org/org/tool.tgz",
    "https://gist.github.com/user/0123abcd",
    "https://gist.github.com/0123abcd",
    "gist:0123abcd",
    "https://git.sr.ht/~user/tool",
    "sourcehut:~user/tool",
    # Bun takes a longer name that starts ``ssh`` for a repository.
    "sshfoo.tgz",
)
NOT_GIT = (
    "https://gitlab.com/group/tool/-/archive/main/tool-main.tar.gz",
    "https://gitlab.com/group/tool/-/tree/main",
    "https://gitlab.com/group/tool/repository/archive.tar.gz",
    "https://gitlab.com/tool",
    "gitlab:group/tool.tar.gz",
    "https://github.com/org",
    "https://github.com/org/tool/",
    "https://github.com/org/tool/tarball/main",
    "https://github.com/org/tool/releases/latest",
    "https://github.com/org/tool/releases/download/v1/tool.tgz",
    "https://github.com/org/tool/archive/refs/tags/v1.zip",
    "https://www.github.com/org/tool/archive/main.tar.gz",
    "github:tool.tgz",
    "https://bitbucket.org/org",
    "https://bitbucket.org/org/tool/get/main.tar.gz",
    "bitbucket:org/tool.tgz",
    "https://gist.github.com/user/0123abcd/raw/x.tar.gz",
    "gist:0123abcd.tgz",
    "https://git.sr.ht/~user",
    "https://git.sr.ht/~user/tool/archive/v1.tar.gz",
    "sourcehut:~user/tool.tar",
    "https://example.com/org/tool",
    "org/tool.tgz",
    "git@example.com:org/tool.tgz",
)
ARCHIVE = "https://gitlab.com/group/tool/-/archive/main/tool-main.tar.gz"


@pytest.mark.parametrize(
    ("target", "expected"),
    [*((target, True) for target in GIT), *((target, False) for target in NOT_GIT)],
)
def test_the_target_is_read_as_bun_resolves_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str, expected: bool
) -> None:
    """``prepare`` asks for trust exactly where Bun would run it.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    target : str
        The target recorded in the global manifest.
    expected : bool
        The answer the case must give.
    """
    assert _trusts_for_prepare(tmp_path, monkeypatch, target) is expected, target


@pytest.mark.parametrize("check", [False, True], ids=["normal", "check"])
def test_an_installed_gitlab_archive_stays_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check: bool
) -> None:
    """Bun runs nothing for it and records no trust, so none is asked for.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    check : bool
        Whether the module runs in check mode.
    """
    manifest: dict[str, object] = {"scripts": {"prepare": "true"}}
    _write_package(tmp_path, manifest)
    _record_target(tmp_path, ARCHIVE)
    bun = _Bun(tmp_path, manifest)

    results = [
        _run(monkeypatch, bun, spec=ARCHIVE, _ansible_check_mode=check)
        for _ in range(2)
    ]

    assert [result["changed"] for result in results] == [False, False], (
        "an idle package reported a change"
    )
    assert TRUST_CMD not in bun.calls, "trust was asked for"
