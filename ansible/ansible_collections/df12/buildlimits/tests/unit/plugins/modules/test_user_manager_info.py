"""Tests for the user_manager_info module."""

from __future__ import annotations

import typing as typ

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    user_accounts,
)
from ansible_collections.df12.buildlimits.plugins.modules import user_manager_info
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.module_test_utils import (
    fail_module,
    run_module,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

# A manager that started before the account joined group 990.
STALE_STATUS = (
    "Name:\tsystemd\nUid:\t4242\t4242\t4242\t4242\n"
    "Gid:\t4242\t4242\t4242\t4242\nGroups:\t4242\n"
)
# A manager restarted after the grant.
CURRENT_STATUS = (
    "Name:\tsystemd\nUid:\t4242\t4242\t4242\t4242\n"
    "Gid:\t4242\t4242\t4242\t4242\nGroups:\t990 4242\n"
)
RUNNING = "ActiveState=active\nSubState=running\nMainPID=812\n"
ACTIVATING = "ActiveState=activating\nSubState=start\nMainPID=812\n"
RELOADING = "ActiveState=reloading\nSubState=reload\nMainPID=812\n"
STOPPED = "ActiveState=inactive\nSubState=dead\nMainPID=0\n"


class FakeSystemctl:
    """Answer ``systemctl show`` with scripted output."""

    def __init__(self, show: str = RUNNING, rc: int = 0) -> None:
        """Script the command's result."""
        self.show = show
        self.rc = rc
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        """Record the command and return its scripted result."""
        self.calls.append(argv)
        return self.rc, self.show, "unit query failed"


class FakeAccounts:
    """Resolve one account and group without touching the host's databases."""

    def __init__(self, *, user_gid: int = 4242, known: bool = True) -> None:
        """Script the account's primary group and whether it exists."""
        self.user_gid = user_gid
        self.known = known
        self.entry = typ.cast(
            "typ.Any",
            type("Entry", (), {"pw_uid": 4242, "pw_gid": user_gid})(),
        )

    def getpwnam(self, name: str) -> typ.Any:  # ruff: ignore[any-type] - pwd entry fake.
        """Return the scripted account entry, or raise when absent."""
        if not self.known:
            raise KeyError(name)
        return self.entry

    def getgrnam(self, name: str) -> object:
        """Return the scripted group entry, or raise when absent."""
        if name != "guild":
            raise KeyError(name)
        return type("Group", (), {"gr_gid": 990})()

    def getgrouplist(self, name: str, gid: int) -> list[int]:
        """Return the account's groups: its primary group and guild."""
        return [gid, 990]


@pytest.fixture(autouse=True)
def fixture_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> FakeAccounts:
    """Install scripted account lookups plus a fixture proc and linger tree."""
    fake = FakeAccounts()
    monkeypatch.setattr(user_accounts.pwd, "getpwnam", fake.getpwnam)
    monkeypatch.setattr(user_accounts.grp, "getgrnam", fake.getgrnam)
    monkeypatch.setattr(user_accounts.os, "getgrouplist", fake.getgrouplist)
    (tmp_path / "proc" / "812").mkdir(parents=True)
    (tmp_path / "proc" / "812" / "status").write_text(STALE_STATUS)
    (tmp_path / "linger").mkdir()
    return fake


def _args(tmp_path: Path) -> dict[str, object]:
    """Return the module arguments pointing at the fixture trees."""
    return {
        "user": "builder",
        "group": "guild",
        "proc_root": str(tmp_path / "proc"),
        "linger_root": str(tmp_path / "linger"),
    }


def test_a_manager_that_predates_the_grant_is_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Account membership and stale process credentials are reported distinctly."""
    monkeypatch.setattr(basic.AnsibleModule, "run_command", FakeSystemctl())
    result = run_module(user_manager_info, _args(tmp_path))
    assert result["user"] == "builder", result
    assert result["uid"] == 4242, result
    assert result["gid"] == 990, result
    assert result["user_exists"] is True, result
    assert result["group_exists"] is True, result
    assert result["account_member"] is True, result
    assert result["linger_enabled"] is False, result
    assert result["unit"] == "user@4242.service", result
    assert result["manager_active_state"] == "active", result
    assert result["manager_pid"] == 812, result
    assert result["manager_running"] is True, result
    assert result["manager_has_group"] is False, result
    assert result["stale"] is True, "a running manager without the group is stale"
    assert result["changed"] is False, "reading the manager changes nothing"


def test_a_query_timeout_bounds_the_systemctl_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A nonzero bound wraps the query so a stalled systemd cannot hang it."""
    (tmp_path / "proc" / "812" / "status").write_text(CURRENT_STATUS)
    commands = FakeSystemctl()
    monkeypatch.setattr(basic.AnsibleModule, "run_command", commands)
    args = _args(tmp_path)
    args["query_timeout"] = 5
    run_module(user_manager_info, args)
    assert commands.calls[0][:3] == ["timeout", "5", "systemctl"], commands.calls


def test_a_deadline_in_the_past_refuses_without_querying(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A retry that starts after the deadline does not run systemd at all."""
    (tmp_path / "proc" / "812" / "status").write_text(CURRENT_STATUS)
    commands = FakeSystemctl()
    monkeypatch.setattr(basic.AnsibleModule, "run_command", commands)
    args = _args(tmp_path)
    args["query_timeout"] = 5
    args["deadline_epoch"] = 1.0
    payload = fail_module(user_manager_info, args)
    assert not commands.calls, "the expired query was not attempted"
    assert "deadline" in str(payload["msg"]), payload


@pytest.mark.parametrize("show", [ACTIVATING, RELOADING])
def test_a_transitional_manager_without_the_group_is_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, show: str
) -> None:
    """A becoming-active manager still owns the process its services inherit."""
    (tmp_path / "proc" / "812" / "status").write_text(STALE_STATUS)
    monkeypatch.setattr(basic.AnsibleModule, "run_command", FakeSystemctl(show=show))
    result = run_module(user_manager_info, _args(tmp_path))
    assert result["manager_running"] is True, result
    assert result["manager_has_group"] is False, result
    assert result["stale"] is True, "a transitional manager with stale groups is stale"


def test_a_restarted_manager_is_not_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A manager that already holds the group is left alone."""
    (tmp_path / "proc" / "812" / "status").write_text(CURRENT_STATUS)
    commands = FakeSystemctl()
    monkeypatch.setattr(basic.AnsibleModule, "run_command", commands)
    result = run_module(user_manager_info, _args(tmp_path))
    assert result["manager_has_group"] is True, result
    assert result["stale"] is False, result
    assert commands.calls[0][:3] == ["systemctl", "show", "user@4242.service"], (
        commands.calls
    )


def test_a_stopped_manager_is_not_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stopped manager has no credentials to judge and is never stale."""
    monkeypatch.setattr(basic.AnsibleModule, "run_command", FakeSystemctl(show=STOPPED))
    result = run_module(user_manager_info, _args(tmp_path))
    assert result["manager_pid"] == 0, result
    assert result["manager_running"] is False, result
    assert result["stale"] is False, result


def test_a_vanished_main_process_is_reported_as_not_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A process that exits mid-check cannot trigger a second restart."""
    (tmp_path / "proc" / "812" / "status").unlink()
    monkeypatch.setattr(basic.AnsibleModule, "run_command", FakeSystemctl())
    result = run_module(user_manager_info, _args(tmp_path))
    assert result["manager_active_state"] == "active", "systemd still reports it"
    assert result["manager_pid"] == 0, result
    assert result["manager_running"] is False, result
    assert result["stale"] is False, result


def test_an_account_without_the_group_is_not_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only account membership makes a missing credential actionable."""
    monkeypatch.setattr(
        user_accounts.os,
        "getgrouplist",
        lambda name, gid: [gid],
    )
    monkeypatch.setattr(basic.AnsibleModule, "run_command", FakeSystemctl())
    result = run_module(user_manager_info, _args(tmp_path))
    assert result["account_member"] is False, result
    assert result["stale"] is False, result


def test_an_absent_account_is_reported_without_a_query(
    fixture_environment: FakeAccounts, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absent account has no unit to describe."""
    fixture_environment.known = False
    commands = FakeSystemctl()
    monkeypatch.setattr(basic.AnsibleModule, "run_command", commands)
    result = run_module(user_manager_info, _args(tmp_path))
    assert result["user_exists"] is False, result
    assert result["uid"] is None, result
    assert result["stale"] is False, result
    assert not commands.calls, "an absent account is never queried"


def test_linger_is_read_from_the_linger_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Linger state comes from logind's marker, not the account database."""
    (tmp_path / "linger" / "builder").touch()
    monkeypatch.setattr(basic.AnsibleModule, "run_command", FakeSystemctl())
    result = run_module(user_manager_info, _args(tmp_path))
    assert result["linger_enabled"] is True, result


def test_a_failed_unit_query_names_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A unit that systemd cannot describe is an error with its command."""
    monkeypatch.setattr(basic.AnsibleModule, "run_command", FakeSystemctl(rc=1))
    result = fail_module(user_manager_info, _args(tmp_path))
    assert "systemctl show user@4242.service failed" in str(result["msg"]), result
    assert "unit query failed" in str(result["msg"]), result


def test_a_missing_group_is_reported_not_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unknown group is reported so the role can name the grant."""
    monkeypatch.setattr(basic.AnsibleModule, "run_command", FakeSystemctl())
    result = run_module(user_manager_info, _args(tmp_path) | {"group": "absent"})
    assert result["group_exists"] is False, result
    assert result["gid"] is None, result
    assert result["account_member"] is False, result
    assert result["stale"] is False, result
