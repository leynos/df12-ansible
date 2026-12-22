"""Run the journald flush recovery tasks through real Ansible.

The role harness runs the production tasks and templates against a temporary
tree and a stateful fake ``systemctl``. This proves what the role writes, when
it reloads, enables and restarts, that it changes nothing the second time, that
it is safe in check mode and that turning it off removes what it installed.
Molecule proves the same against a real service manager and a real journald.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
from system_journald_flush_support import (
    ROLE_DIR,
    SERVICE,
    TIMER,
    mutating,
    prepare_case,
    read_calls,
    role_variables,
)
from system_journald_role_support import failure_messages

if typ.TYPE_CHECKING:
    from role_harness import RoleResult
    from system_journald_flush_support import Case


def _converge(
    tmp_path: Path, **overrides: object
) -> tuple[Case, RoleResult, dict[str, object]]:
    """Prepare a case and apply the role once.

    Returns
    -------
    tuple[Case, RoleResult, dict[str, object]]
        The case, the outcome and the variables used.
    """
    case = prepare_case(tmp_path)
    variables = role_variables(case.root, **overrides)
    return case, case.harness.converge(variables), variables


class TestFlushRecoveryRole:
    """The role's tasks, run through real Ansible against a fake service manager."""

    def test_a_fresh_converge_installs_enables_and_starts(self, tmp_path: Path) -> None:
        """The script, the two units and the timer's enablement appear together.

        Parameters
        ----------
        tmp_path : Path
            Disposable root for the harness and the fake host.
        """
        case, result, variables = _converge(tmp_path)

        assert result.is_successful(), result
        directory = Path(str(variables["system_journald_flush_install_directory"]))
        for module in sorted((ROLE_DIR / "files").glob("journald_flush_*.py")):
            assert (directory / module.name).read_bytes() == module.read_bytes(), (
                f"{module.name} must be installed as the role ships it"
            )
        script = directory / "journald_flush_recovery.py"
        assert (script.stat().st_mode & 0o777) == 0o755, "the script must be executable"
        assert (directory / "journald_flush_policy.py").stat().st_mode & 0o111 == 0, (
            "the modules the script imports are not executable"
        )
        units = Path(str(variables["system_journald_flush_unit_directory"]))
        assert (units / SERVICE).read_text("utf-8").count("ExecStart=") == 1, (
            "service written"
        )
        assert "OnUnitInactiveSec=5min" in (units / TIMER).read_text("utf-8"), (
            "timer written"
        )
        assert mutating(read_calls(case.calls)) == [
            ["daemon-reload"],
            ["enable", "--now", TIMER],
        ], "reload first, then enable and start the timer"

    def test_an_unchanged_rerun_changes_nothing(self, tmp_path: Path) -> None:
        """A second converge neither rewrites, reloads nor restarts.

        Parameters
        ----------
        tmp_path : Path
            Disposable root for the harness and the fake host.
        """
        case, first, variables = _converge(tmp_path)
        assert first.is_successful(), first
        case.calls.unlink()

        second = case.harness.converge(variables)

        assert second.is_successful(), second
        assert second.changed_count == 0, "an unchanged host must report no change"
        assert mutating(read_calls(case.calls)) == [], (
            "no manager state may change again"
        )

    def test_a_changed_limit_reloads_but_does_not_restart_the_timer(
        self, tmp_path: Path
    ) -> None:
        """Only the service text changes, so only a reload is needed.

        Parameters
        ----------
        tmp_path : Path
            Disposable root for the harness and the fake host.
        """
        case, first, variables = _converge(tmp_path)
        assert first.is_successful(), first
        case.calls.unlink()

        changed = case.harness.converge({
            **variables,
            "system_journald_flush_oversize": "shed",
        })

        assert changed.is_successful(), changed
        assert "--oversize shed" in (
            Path(str(variables["system_journald_flush_unit_directory"])) / SERVICE
        ).read_text("utf-8"), "the new policy reaches the unit"
        assert mutating(read_calls(case.calls)) == [["daemon-reload"]], (
            "the service is read at each start, so the timer is left running"
        )

    def test_a_changed_interval_restarts_the_running_timer(
        self, tmp_path: Path
    ) -> None:
        """A timer's schedule is read when it starts, so it is restarted.

        Parameters
        ----------
        tmp_path : Path
            Disposable root for the harness and the fake host.
        """
        case, first, variables = _converge(tmp_path)
        assert first.is_successful(), first
        case.calls.unlink()

        changed = case.harness.converge({
            **variables,
            "system_journald_flush_interval": "10min",
        })

        assert changed.is_successful(), changed
        assert mutating(read_calls(case.calls)) == [
            ["daemon-reload"],
            ["restart", TIMER],
        ], "reload, then restart the timer under its new schedule"

    def test_check_mode_reports_the_change_and_writes_nothing(
        self, tmp_path: Path
    ) -> None:
        """A dry run on a clean host says what would change and changes nothing.

        Parameters
        ----------
        tmp_path : Path
            Disposable root for the harness and the fake host.
        """
        case = prepare_case(tmp_path)
        variables = role_variables(case.root)

        result = case.harness.check(variables)

        assert result.is_successful(), result
        assert result.changed_count > 0, "check mode must report the pending install"
        assert not Path(
            str(variables["system_journald_flush_install_directory"])
        ).exists(), "check mode must not install the script"
        assert mutating(read_calls(case.calls)) == [], (
            "check mode must not touch systemd"
        )

    def test_turning_it_off_removes_what_was_installed(self, tmp_path: Path) -> None:
        """Disabling stops and disables the timer and removes the files.

        Parameters
        ----------
        tmp_path : Path
            Disposable root for the harness and the fake host.
        """
        case, first, variables = _converge(tmp_path)
        assert first.is_successful(), first
        case.calls.unlink()

        off = case.harness.converge({
            **variables,
            "system_journald_flush_recovery": False,
        })

        assert off.is_successful(), off
        assert not Path(
            str(variables["system_journald_flush_install_directory"])
        ).exists(), "script gone"
        units = Path(str(variables["system_journald_flush_unit_directory"]))
        assert not (units / SERVICE).exists(), "service gone"
        assert not (units / TIMER).exists(), "timer gone"
        assert mutating(read_calls(case.calls)) == [
            ["disable", "--now", TIMER],
            ["daemon-reload"],
        ], "stop the timer before its file goes, then reload"
        again = case.harness.converge({
            **variables,
            "system_journald_flush_recovery": False,
        })
        assert again.changed_count == 0, "a second disabled run changes nothing"

    def test_off_on_a_host_that_never_had_it_does_nothing(self, tmp_path: Path) -> None:
        """Opting out is not an action when there is nothing to remove.

        Parameters
        ----------
        tmp_path : Path
            Disposable root for the harness and the fake host.
        """
        case, result, _ = _converge(tmp_path, system_journald_flush_recovery=False)

        assert result.is_successful(), result
        assert result.changed_count == 0, "nothing to remove means no change"
        assert mutating(read_calls(case.calls)) == [], "systemd is left alone"

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("system_journald_flush_interval", "soon"),
            ("system_journald_flush_interval", "0min"),
            ("system_journald_flush_interval", "5 min"),
            ("system_journald_flush_max_runtime_size", "512"),
            ("system_journald_flush_max_runtime_size", "8M"),
            ("system_journald_flush_max_runtime_size", "1.5G"),
            ("system_journald_flush_oversize", "delete"),
            ("system_journald_flush_backoff_seconds", 30),
            ("system_journald_flush_backoff_seconds", 90000),
            ("system_journald_flush_backoff_seconds", "3600"),
            ("system_journald_flush_backoff_seconds", True),
        ],
    )
    def test_bad_settings_are_refused_before_anything_is_written(
        self, tmp_path: Path, name: str, value: object
    ) -> None:
        """A value the script or systemd would reject never reaches the host.

        Parameters
        ----------
        tmp_path : Path
            Disposable root for the harness and the fake host.
        name : str
            The setting under test.
        value : object
            A value the role must refuse.
        """
        case = prepare_case(tmp_path)
        variables = role_variables(case.root, **{name: value})

        result = case.harness.converge(variables)

        assert not result.is_successful(), f"{name}={value!r} must be refused"
        messages = failure_messages(case.events)
        assert any("[system-journald-flush-invalid-setting]" in m for m in messages), (
            f"the refusal must say what is wrong: {messages}"
        )
        assert not Path(
            str(variables["system_journald_flush_install_directory"])
        ).exists(), "a refused run must not install the script"
        assert mutating(read_calls(case.calls)) == [], (
            "a refused run must not touch systemd"
        )
