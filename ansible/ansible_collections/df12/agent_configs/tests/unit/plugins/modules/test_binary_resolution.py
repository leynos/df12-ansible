"""Resolve installer executables without Ansible or a live installer.

The Bun state helper and the ``cargo_binstall`` and ``uv_tool`` modules bind
``binary_common.resolve_binary``. Cargo and uv resolve their executable before
doing work; Bun inspects package state first and resolves its executable only
when an install or trust step is needed. The shared resolver
takes only the configured executable name or path and raises ``ValueError``
when resolution fails, so it can be exercised without an ``AnsibleModule`` or a
mock module.  The cases below run against every binding, so a module that stops
binding the name fails here rather than only in the module tests that
monkeypatch it.  They cover the exact failure message, a real executable on
disk, a bare command name found by searching ``PATH``, and a file that exists
but cannot be executed, which is the negative control that stops the happy path
from passing on a name-only check.

Run this focused module with ``uv run pytest -q
ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/modules/test_binary_resolution.py``.
"""

from __future__ import annotations

import pathlib
import re
import stat

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import binary_common
from ansible_collections.df12.agent_configs.plugins.modules import (
    cargo_binstall,
    uv_tool,
)
from ansible_collections.df12.packaging.plugins.module_utils import bun_common

_MISSING_NAME = "definitely-not-a-real-installer"

# Each value is read off the module that binds it, so a module that stops
# importing the resolver fails at collection time rather than going uncovered.
_RESOLVERS = {
    "binary_common": binary_common.resolve_binary,
    "bun_global": bun_common.resolve_binary,
    "cargo_binstall": cargo_binstall.resolve_binary,
    "uv_tool": uv_tool.resolve_binary,
}


def _write_script(path: pathlib.Path, *, executable: bool) -> pathlib.Path:
    """Write a tiny script to ``path`` with the executable bit set as asked."""
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    if executable:
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.mark.parametrize("resolver_name", sorted(_RESOLVERS))
def test_resolve_binary_reports_missing_executable(resolver_name: str) -> None:
    """Report an executable that does not exist anywhere.

    Parameters
    ----------
    resolver_name : str
        Key of the resolver under test.

    Asserted behaviour
    ------------------
    The resolver raises ``ValueError`` carrying
    ``Could not find executable: <name>``.
    """
    expected = f"Could not find executable: {_MISSING_NAME}"

    with pytest.raises(ValueError, match=f"^{re.escape(expected)}$"):
        _RESOLVERS[resolver_name](_MISSING_NAME)


@pytest.mark.parametrize("resolver_name", sorted(_RESOLVERS))
def test_resolve_binary_returns_executable_path(
    resolver_name: str, tmp_path: pathlib.Path
) -> None:
    """Return the path of an executable named by an absolute path.

    Parameters
    ----------
    resolver_name : str
        Key of the resolver under test.
    tmp_path : pathlib.Path
        Provides an isolated directory for the stub executable.

    Asserted behaviour
    ------------------
    The resolver returns the supplied path unchanged.
    """
    executable = _write_script(tmp_path / "installer", executable=True)

    assert _RESOLVERS[resolver_name](str(executable)) == str(executable), (
        "an executable path should resolve to itself"
    )


@pytest.mark.parametrize("resolver_name", sorted(_RESOLVERS))
def test_resolve_binary_finds_bare_command_on_path(
    resolver_name: str, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resolve a bare command name by searching ``PATH``.

    Parameters
    ----------
    resolver_name : str
        Key of the resolver under test.
    tmp_path : pathlib.Path
        Provides the only directory on the search path.
    monkeypatch : pytest.MonkeyPatch
        Replaces ``PATH`` for the duration of the test.

    Asserted behaviour
    ------------------
    A bare command name resolves to the absolute path of the executable found
    on ``PATH``, so the default ``bun_path=bun`` spelling works.  An
    implementation that only understood explicit paths would fail here rather
    than pass every other test in this module.
    """
    executable = _write_script(tmp_path / "installer", executable=True)
    monkeypatch.setenv("PATH", str(tmp_path))

    assert _RESOLVERS[resolver_name]("installer") == str(executable), (
        "a bare command name should resolve through PATH"
    )


@pytest.mark.parametrize("resolver_name", sorted(_RESOLVERS))
def test_resolve_binary_reports_non_executable_file(
    resolver_name: str, tmp_path: pathlib.Path
) -> None:
    """Report a path that exists but cannot be executed.

    Parameters
    ----------
    resolver_name : str
        Key of the resolver under test.
    tmp_path : pathlib.Path
        Provides an isolated directory for the non-executable stub.

    Asserted behaviour
    ------------------
    The resolver raises ``ValueError`` naming the requested path, so presence
    on disk alone is not treated as resolution.
    """
    candidate = _write_script(tmp_path / "installer", executable=False)
    expected = f"Could not find executable: {candidate}"

    with pytest.raises(ValueError, match=f"^{re.escape(expected)}$"):
        _RESOLVERS[resolver_name](str(candidate))
