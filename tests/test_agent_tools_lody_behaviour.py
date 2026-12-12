"""Behaviour tests for Lody service handling in the ``agent_tools`` role.

The suite applies the role through the shared harness in
``test_agent_tools_service_utils.py``, which runs a localhost playbook with a
fake ``systemctl`` on ``PATH``. It proves the operator-visible Lody service
decisions that static YAML parsing cannot: the missing-token, explicit-disable
and null-token paths, and the CodeGraph ownership hand-off they share.
"""

from pathlib import Path

from test_agent_tools_service_utils import (
    AgentToolsRoleRunConfig,
    read_logged_argv,
    run_agent_tools_role,
)

TASKS_MAX_DROPIN = Path(
    ".config/systemd/user/lody-daemon.service.d/zz-agent-tools-tasks-max.conf"
)
TASKS_MAX_SHOW_CALL = [
    "--user",
    "show",
    "lody-daemon.service",
    "--property=TasksMax,DropInPaths",
]


def _assert_task_limit_guard_skipped(home_dir: Path, calls: list[list[str]]) -> None:
    """Protect the managed drop-in and effective-value query from guard paths."""
    assert not (home_dir / TASKS_MAX_DROPIN).exists(), (
        "a disabled or unauthenticated Lody service must not receive a drop-in"
    )
    assert TASKS_MAX_SHOW_CALL not in calls, (
        "a disabled or unauthenticated Lody service must skip the task-limit query"
    )


def test_lody_enabled_without_auth_token_leaves_existing_daemon_service(
    tmp_path: Path,
) -> None:
    """Protect the missing-token path for an enabled Lody service.

    An enabled Lody without an auth token must leave an existing unit file and
    the service state untouched, because the role cannot authenticate. The test
    passes when the run mutates nothing.

    """
    home_dir = tmp_path / "home"
    service_file = home_dir / ".config/systemd/user/lody-daemon.service"
    service_file.parent.mkdir(parents=True, exist_ok=True)
    service_file.write_text("# existing daemon service\n", encoding="utf-8")

    result = run_agent_tools_role(
        AgentToolsRoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            role_tasks_from="lody_daemon.yml",
            lody_enabled=True,
            include_auth_token=False,
        )
    )

    assert result.returncode == 0, result.stderr + result.stdout
    assert service_file.read_text(encoding="utf-8") == "# existing daemon service\n", (
        "enabled Lody without an auth token must leave the service file unchanged, "
        f"got {service_file.read_text(encoding='utf-8')!r}"
    )
    systemctl_calls = read_logged_argv(tmp_path / "systemctl.jsonl")
    assert not any("lody-daemon.service" in call for call in systemctl_calls), (
        "Lody service state must not be mutated when Lody is enabled but the "
        f"auth token is unavailable; saw systemctl calls {systemctl_calls!r}"
    )
    _assert_task_limit_guard_skipped(home_dir, systemctl_calls)


def test_lody_explicitly_disabled_stops_daemon_service(tmp_path: Path) -> None:
    """Protect the explicit-disable path for a Lody service.

    An explicitly disabled Lody with an existing unit file must stop and
    disable it so the service cannot restart. The test passes when the run
    invokes both operations for ``lody-daemon.service``.

    """
    home_dir = tmp_path / "home"
    service_file = home_dir / ".config/systemd/user/lody-daemon.service"
    service_file.parent.mkdir(parents=True, exist_ok=True)
    service_file.write_text("# disabled daemon service\n", encoding="utf-8")

    result = run_agent_tools_role(
        AgentToolsRoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            role_tasks_from="lody_daemon.yml",
            lody_enabled=False,
            include_auth_token=False,
        )
    )

    assert result.returncode == 0, result.stderr + result.stdout
    systemctl_calls = read_logged_argv(tmp_path / "systemctl.jsonl")
    lody_systemctl_calls = [
        call for call in systemctl_calls if "lody-daemon.service" in call
    ]
    assert lody_systemctl_calls, (
        "explicitly disabled Lody should invoke systemctl for lody-daemon.service"
    )
    assert any("stop" in call for call in lody_systemctl_calls), (
        "explicitly disabled Lody should stop lody-daemon.service; saw "
        f"{lody_systemctl_calls!r}"
    )
    assert any("disable" in call for call in lody_systemctl_calls), (
        "explicitly disabled Lody should disable lody-daemon.service; saw "
        f"{lody_systemctl_calls!r}"
    )
    _assert_task_limit_guard_skipped(home_dir, systemctl_calls)


def test_disabled_codegraph_management_stops_existing_daemon_service(
    tmp_path: Path,
) -> None:
    """Protect the CodeGraph ownership hand-off for a pre-existing unit.

    With CodeGraph management disabled and a unit file already present, the
    role must release the service so it cannot restart under the old owner.
    The test passes when the run stops and disables
    ``codegraph-daemon.service``.

    """
    home_dir = tmp_path / "home"
    service_file = home_dir / ".config/systemd/user/codegraph-daemon.service"
    service_file.parent.mkdir(parents=True, exist_ok=True)
    service_file.write_text("# existing CodeGraph daemon service\n", encoding="utf-8")

    result = run_agent_tools_role(
        AgentToolsRoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            lody_enabled=False,
            include_auth_token=False,
        )
    )

    assert result.returncode == 0, result.stderr + result.stdout
    systemctl_calls = read_logged_argv(tmp_path / "systemctl.jsonl")
    codegraph_systemctl_calls = [
        call for call in systemctl_calls if "codegraph-daemon.service" in call
    ]
    assert codegraph_systemctl_calls, (
        "disabling CodeGraph management must invoke systemctl for the existing "
        "codegraph-daemon.service"
    )
    assert any("stop" in call for call in codegraph_systemctl_calls), (
        "disabling CodeGraph management must stop codegraph-daemon.service; saw "
        f"{codegraph_systemctl_calls!r}"
    )
    assert any("disable" in call for call in codegraph_systemctl_calls), (
        "disabling CodeGraph management must disable codegraph-daemon.service; "
        f"saw {codegraph_systemctl_calls!r}"
    )


def test_lody_verbose_diagnostic_does_not_render_auth_token(tmp_path: Path) -> None:
    """Protect the verbose Lody diagnostic from disclosing the auth token.

    A disabled Lody with an auth token present must report the token as
    available and the selected action, without printing the token itself. The
    test passes when the record fragments appear and the sentinel marker does
    not.

    """
    sentinel_marker = "sentinel-lody-marker-must-not-render"
    home_dir = tmp_path / "home"
    service_file = home_dir / ".config/systemd/user/lody-daemon.service"
    service_file.parent.mkdir(parents=True, exist_ok=True)
    service_file.write_text("# disabled daemon service\n", encoding="utf-8")

    result = run_agent_tools_role(
        AgentToolsRoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            role_tasks_from="lody_daemon.yml",
            lody_enabled=False,
            include_auth_token=True,
            auth_marker=sentinel_marker,
            verbose=True,
        )
    )

    output = result.stderr + result.stdout
    assert result.returncode == 0, output
    assert all(
        fragment in output
        for fragment in (
            "lody daemon:",
            "token_available=true",
            "action=stop disabled service",
        )
    ), "Required fragments must be present"
    assert sentinel_marker not in output, (
        "Lody diagnostics must not disclose the auth token marker; output was "
        f"{output!r}"
    )


def test_lody_null_auth_token_entry_skips_enabled_service(tmp_path: Path) -> None:
    """Protect the enabled Lody path against a null host token entry.

    A null ``agent_tools_lody_auth_token`` must be treated as no token at all: the
    role reports the token as unavailable and leaves the service alone. The
    test passes when the diagnostic shows the skip action, the unit file is
    unchanged, and no Lody service call is made.

    """
    home_dir = tmp_path / "home"
    service_file = home_dir / ".config/systemd/user/lody-daemon.service"
    service_file.parent.mkdir(parents=True, exist_ok=True)
    service_file.write_text("# existing daemon service\n", encoding="utf-8")

    result = run_agent_tools_role(
        AgentToolsRoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            role_tasks_from="lody_daemon.yml",
            lody_enabled=True,
            include_auth_token=True,
            auth_marker=None,
            verbose=True,
        )
    )

    output = result.stderr + result.stdout
    assert result.returncode == 0, output
    assert service_file.read_text(encoding="utf-8") == "# existing daemon service\n", (
        "a null Lody auth token must leave the enabled-service file unchanged, got "
        f"{service_file.read_text(encoding='utf-8')!r}"
    )
    assert all(
        fragment in output
        for fragment in (
            "lody daemon:",
            "token_available=false",
            "action=skip enabled service without token",
        )
    ), "Required fragments must be present"
    systemctl_calls = read_logged_argv(tmp_path / "systemctl.jsonl")
    assert not any("lody-daemon.service" in call for call in systemctl_calls), (
        "a null token entry must not mutate Lody service state; saw systemctl "
        f"calls {systemctl_calls!r}"
    )
    _assert_task_limit_guard_skipped(home_dir, systemctl_calls)
