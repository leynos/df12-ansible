"""Require the admission install receipt to identify its Git repository."""

from __future__ import annotations

import typing as typ
from pathlib import Path

from admission_package_install import install_vars, restart_marker, run, uv_calls

if typ.TYPE_CHECKING:
    from role_harness import RoleHarness


def test_a_repository_only_change_reinstalls_and_notifies(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """Changing only the source repository owes a new install and restart."""
    initial_vars = install_vars(tmp_path)
    repository_a = str(initial_vars["admission_package_repository"])
    repository_b = "https://example.invalid/buildlimits-mirror.git"
    revision = str(initial_vars["admission_package_rev"])
    python = str(initial_vars["admission_python"])
    notification = tmp_path / "home/restart-notified"

    first = run(install_harness, initial_vars)
    assert first.is_successful(), first
    assert restart_marker(tmp_path).exists(), "the first install owes a restart"
    assert notification.exists(), "the first install must notify its handler"
    restart_marker(tmp_path).unlink()
    notification.unlink()

    second = run(
        install_harness,
        {**initial_vars, "admission_package_repository": repository_b},
    )

    assert second.is_successful(), second
    assert uv_calls(tmp_path) == [
        f"tool install --python {python} --reinstall --force --compile-bytecode "
        f"buildlimits @ git+{repository}@{revision}"
        for repository in (repository_a, repository_b)
    ], "a repository-only change must install the same pin from the new source"
    assert restart_marker(tmp_path).exists(), "the new source owes a restart"
    assert notification.exists(), "the new source must notify its handler"
