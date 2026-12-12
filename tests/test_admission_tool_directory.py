"""Path identity contracts for the admission role's uv tool directory."""

from __future__ import annotations

import typing as typ

from admission_package_install import install_vars, run, tools_root, uv_calls

if typ.TYPE_CHECKING:
    from pathlib import Path

    from role_harness import RoleHarness


def test_a_symlinked_uv_tool_directory_remains_current(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """A tool-directory alias must not make a current install look stale."""
    tools = tools_root(tmp_path)
    tools.parent.mkdir(parents=True)
    (tools.parent / "tools-alias").symlink_to(tools)
    variables = install_vars(tmp_path)
    first = run(install_harness, variables)
    assert first.is_successful(), first
    (tmp_path / "home/restart-notified").unlink()

    result = run(install_harness, variables)

    assert result.is_successful(), result
    assert result.changed_count == 0, result
    assert len(uv_calls(tmp_path)) == 1, "the alias must not trigger a reinstall"
    assert not (tmp_path / "home/restart-notified").exists(), (
        "the alias must not trigger a supervisor restart"
    )
