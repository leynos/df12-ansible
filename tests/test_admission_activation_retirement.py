"""Exercise the production activation verifier before legacy retirement."""

from __future__ import annotations

import json
import typing as typ

from admission_package_install import ADMISSION_ROLE, restart_marker, tools_root
from admission_verify_role_helpers import _healthy_status
from role_harness.runner_models import FailedRoleResult

if typ.TYPE_CHECKING:
    from pathlib import Path

    from admission_verify_role_fixtures import VerificationCase

pytest_plugins = ("admission_verify_role_fixtures",)


def _arrange_activation_case(
    tmp_path: Path, verification_case: VerificationCase
) -> tuple[Path, Path]:
    """Arrange this file's production activation and pending legacy state.

    Returns
    -------
    tuple[Path, Path]
        Legacy tool path and pending-restart marker, in that order.
    """
    role = tmp_path / "collections/ansible_collections/df12/buildlimits/roles/admission"
    (role / "tasks/main.yml").write_text(
        "---\n"
        "- name: Run production admission activation\n"
        f"  ansible.builtin.include_tasks: {ADMISSION_ROLE / 'tasks/activate.yml'}\n",
        encoding="utf-8",
    )
    (role / "handlers").mkdir()
    (role / "handlers/main.yml").symlink_to(ADMISSION_ROLE / "handlers/main.yml")
    home = tmp_path / "home"
    tools = home / ".local/share/uv/tools"
    legacy = tools_root(tmp_path) / "build-limits"
    legacy.mkdir(parents=True)
    marker = restart_marker(tmp_path)
    marker.parent.mkdir(parents=True)
    marker.touch()
    verification_case.role_variables.update({
        "admission_home": str(home),
        "admission_uv_tool_dir": {"stdout": str(tools)},
        "admission_releases_dir": str(home / ".local/share/buildlimits-releases"),
        "admission_restart_marker": str(marker),
        "admission_activate": True,
        "admission_units": {"changed": False},
        "admission_sccache_unit": {"changed": False},
        "ansible_async_dir": str(tmp_path / "runner/home/.ansible_async"),
    })
    return legacy, marker


def test_failed_production_verification_keeps_legacy_until_a_healthy_retry(
    tmp_path: Path, verification_case: VerificationCase
) -> None:
    """Keep the legacy tool until production verification succeeds.

    A completed restart clears its marker before the status query. Retirement
    still depends on that separate health check.

    Parameters
    ----------
    tmp_path : Path
        Isolated root for the disposable role and managed files.
    verification_case : VerificationCase
        Harness that runs production activation and verification tasks.
    """
    legacy, marker = _arrange_activation_case(tmp_path, verification_case)

    unhealthy = verification_case.run([
        {"rc": 0, "stdout": json.dumps({"healthy": False, "cache_mode": "sccache"})}
    ])

    assert isinstance(unhealthy, FailedRoleResult), unhealthy
    assert legacy.exists(), "failed production verification must stop retirement"
    assert not marker.exists(), "the successful restart alone clears its marker"

    healthy = verification_case.run([{"rc": 0, "stdout": _healthy_status()}])

    assert healthy.is_successful(), healthy
    assert not legacy.exists(), "retirement follows a healthy production query"


def test_check_mode_reports_pending_restart_without_running_or_clearing_it(
    tmp_path: Path, verification_case: VerificationCase
) -> None:
    """Report pending activation without changing persistent host state.

    Parameters
    ----------
    tmp_path : Path
        Isolated root for the disposable role and managed files.
    verification_case : VerificationCase
        Harness with stubbed service commands and production activation tasks.
    """
    legacy, marker = _arrange_activation_case(tmp_path, verification_case)
    verification_case.service_properties.write_text(
        json.dumps({
            "LoadState": "loaded",
            "UnitFileState": "enabled",
            "ActiveState": "active",
            "SubState": "running",
            "Result": "success",
            "ExecMainStatus": "0",
            "MainPID": str(verification_case.supervisor.pid),
            "NRestarts": "0",
        }),
        encoding="utf-8",
    )
    verification_case.command_log.write_text("", encoding="utf-8")

    result = verification_case.harness.check(verification_case.role_variables)

    assert result.is_successful(), result
    assert result.changed_count > 0, "the pending restart must be reported"
    assert marker.exists(), "check mode cannot clear restart intent"
    assert legacy.exists(), "check mode cannot retire the legacy environment"
    commands = [
        json.loads(line)
        for line in verification_case.command_log.read_text(
            encoding="utf-8"
        ).splitlines()
    ]
    assert not any(
        event["command"] == "systemctl" and "restart" in event["argv"]
        for event in commands
    ), "check mode must not execute a supervisor restart"
