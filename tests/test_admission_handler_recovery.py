"""Run the admission role's production restart handler across a failed retry."""

from __future__ import annotations

import os
import shlex
import typing as typ

import pytest
import yaml
from admission_package_install import (
    ADMISSION_ROLE,
    ADOPTION_TASKS,
    INSTALL_TASKS,
    RETIRE_TASKS,
    UNITS_TASKS,
    install_vars,
    restart_marker,
    tools_root,
    units_vars,
    uv_calls,
)
from role_harness import RoleHarness, RoleHarnessConfig
from role_harness.runner_models import FailedRoleResult

if typ.TYPE_CHECKING:
    from pathlib import Path


def _install_systemctl_stub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate this file's handler test from the host user manager."""
    stub_dir = tmp_path / "systemctl-stub"
    stub_dir.mkdir()
    systemctl = stub_dir / "systemctl"
    log = stub_dir / "systemctl.log"
    systemctl.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> {shlex.quote(str(log))}\n'
        f'if [ "$*" = "--user restart buildlimits-supervisor.service" ] '
        f'&& [ -e "{tmp_path}/fail-restart" ]; then exit 1; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    systemctl.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub_dir}:{os.environ['PATH']}")


def _make_handler_harness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> RoleHarness:
    """Build a disposable role over production tasks and handlers.

    Parameters
    ----------
    tmp_path : Path
        Disposable collection and managed home root.
    monkeypatch : pytest.MonkeyPatch
        Isolates the systemctl command used by the production handler.

    Returns
    -------
    RoleHarness
        A local role harness with the original task and handler files.
    """
    role = tmp_path / "ansible_collections/handler_tests/contracts/roles/recovery"
    (role / "tasks").mkdir(parents=True)
    (role / "handlers").mkdir()
    (role / "handlers/main.yml").symlink_to(ADMISSION_ROLE / "handlers/main.yml")
    (role / "templates").symlink_to(ADMISSION_ROLE / "templates")
    collection = tmp_path / "ansible_collections/df12"
    collection.mkdir()
    (collection / "buildlimits").symlink_to(ADMISSION_ROLE.parents[1])
    tasks: list[dict[str, object]] = [
        {"name": "Install", "ansible.builtin.include_tasks": str(INSTALL_TASKS)},
        {"name": "Render units", "ansible.builtin.include_tasks": str(UNITS_TASKS)},
        {
            "name": "Queue a pending restart",
            "ansible.builtin.include_tasks": str(ADOPTION_TASKS),
            "vars": {"admission_adoption_mode": "notify"},
        },
        {"name": "Apply production handler", "ansible.builtin.meta": "flush_handlers"},
        {
            "name": "Require completed restart",
            "ansible.builtin.include_tasks": str(ADOPTION_TASKS),
            "vars": {"admission_adoption_mode": "require"},
            "when": "admission_activate | bool",
        },
        {
            "name": "Require successful verification",
            "ansible.builtin.assert": {"that": ["admission_verified | bool"]},
            "when": "admission_activate | bool",
        },
        {
            "name": "Retire legacy tool",
            "ansible.builtin.include_tasks": str(RETIRE_TASKS),
            "when": "admission_activate | bool",
        },
    ]
    (role / "tasks/main.yml").write_text(
        yaml.safe_dump(tasks, sort_keys=False), encoding="utf-8"
    )
    _install_systemctl_stub(tmp_path, monkeypatch)
    return RoleHarness(
        tmp_path / "runner",
        "handler_tests.contracts.recovery",
        config=RoleHarnessConfig(
            repo_root=tmp_path, collections_path=tmp_path / "ansible_collections"
        ),
    )


@pytest.fixture
def handler_harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RoleHarness:
    """Run the production restart path in a disposable role.

    Parameters
    ----------
    tmp_path : Path
        Disposable root for this test.
    monkeypatch : pytest.MonkeyPatch
        Isolates systemctl from the host's user manager.

    Returns
    -------
    RoleHarness
        A local harness whose handlers are the production handlers.
    """
    return _make_handler_harness(tmp_path, monkeypatch)


def test_failed_production_restart_keeps_intent_and_legacy_until_retry(
    tmp_path: Path, handler_harness: RoleHarness
) -> None:
    """Retain restart intent and the old tool until a handler retry succeeds.

    Parameters
    ----------
    tmp_path : Path
        Isolated role, command stub and managed home root.
    handler_harness : RoleHarness
        Disposable role using production install, unit and handler tasks.
    """
    legacy = tools_root(tmp_path) / "build-limits"
    legacy.mkdir(parents=True)
    fail_restart = tmp_path / "fail-restart"
    fail_restart.touch()
    variables = {
        **units_vars(tmp_path),
        **install_vars(tmp_path),
        "admission_uid": {"stdout": str(os.getuid())},
        "admission_activate": True,
        "admission_verified": True,
        "ansible_async_dir": str(tmp_path / "runner/home/.ansible_async"),
    }

    first = handler_harness.converge(variables)

    assert isinstance(first, FailedRoleResult), first
    assert restart_marker(tmp_path).exists(), "the failed handler must retain intent"
    assert legacy.exists(), "failure must prevent retirement"
    assert len(uv_calls(tmp_path)) == 1, "the package was installed before restart"
    log = tmp_path / "systemctl-stub/systemctl.log"
    restart_command = "--user restart buildlimits-supervisor.service"
    assert log.read_text(encoding="utf-8").splitlines().count(restart_command) == 1, (
        "the failed handler should have attempted one supervisor restart"
    )

    fail_restart.unlink()
    second = handler_harness.converge(variables)

    assert second.is_successful(), second
    assert not restart_marker(tmp_path).exists(), "success clears restart intent"
    assert not legacy.exists(), "retirement follows the successful restart"
    assert len(uv_calls(tmp_path)) == 1, "retry should reuse the installed pin"
    assert log.read_text(encoding="utf-8").splitlines().count(restart_command) == 2, (
        "the retry should attempt a second supervisor restart"
    )
