"""Tests for the guildmaster_info module."""

from __future__ import annotations

import dataclasses
import os
import typing as typ

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    guildmaster_pool,
)
from ansible_collections.df12.buildlimits.plugins.modules import guildmaster_info
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.module_test_utils import (
    fail_module,
    run_module,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

SHOW = (
    "ActiveState=active\nSubState=running\nResult=success\nExecMainStatus=0\n"
    "MainPID=812\nInvocationID=7c1d\n"
)
STOPPED = "ActiveState=inactive\nSubState=dead\nResult=success\nExecMainStatus=0\n"


def show_output(
    *, invocation: str = "7c1d", active_state: str = "active", main_pid: str = "812"
) -> str:
    """Build ``systemctl show`` output for one unit state.

    Parameters
    ----------
    invocation : str
        The unit's ``InvocationID``; empty when it has never started.
    active_state : str
        The unit's ``ActiveState``.
    main_pid : str
        The unit's ``MainPID``.

    Returns
    -------
    str
        ``KEY=VALUE`` lines in the order ``systemctl show`` prints them.
    """
    sub_state = "running" if active_state == "active" else "dead"
    return (
        f"ActiveState={active_state}\nSubState={sub_state}\nResult=success\n"
        f"ExecMainStatus=0\nMainPID={main_pid}\nInvocationID={invocation}\n"
    )


@dataclasses.dataclass(frozen=True, slots=True)
class Scripted:
    """The answers one fake command run gives.

    Parameters
    ----------
    shows : tuple[str, ...]
        ``systemctl show`` answers in call order; the last entry repeats.
    journals : dict[str, str]
        Journal text keyed by invocation ID.
    show_rc : int
        Return code for the first ``systemctl show``.
    journal_rc : int
        Return code for every ``journalctl`` call.
    recheck_rc : int
        Return code for the ``systemctl show`` that follows the journal
        query. Zero defers to *show_rc*.
    """

    shows: tuple[str, ...] = (SHOW,)
    journals: dict[str, str] = dataclasses.field(default_factory=dict)
    show_rc: int = 0
    journal_rc: int = 0
    recheck_rc: int = 0


DEFAULT_SCRIPT = Scripted()


class FakeCommands:
    """Answer ``systemctl show`` and ``journalctl`` with scripted output.

    Responses are ordered: the first ``systemctl show`` gets *shows[0]*, the
    next *shows[1]*, and later reads repeat the last one, as a real recheck
    would while the unit stays put. Journals are keyed by invocation ID so a
    test can prove which invocation's messages were read.
    """

    def __init__(self, scripted: Scripted = DEFAULT_SCRIPT) -> None:
        """Script the two commands' output."""
        self.shows = list(scripted.shows)
        self.journals = scripted.journals
        self.show_rc = scripted.show_rc
        self.journal_rc = scripted.journal_rc
        self.recheck_rc = scripted.recheck_rc
        self.calls: list[list[str]] = []
        self._show_count = 0

    def _show(self) -> tuple[int, str, str]:
        """Return the next scripted unit state, repeating the last."""
        first_read = self._show_count == 0
        index = min(self._show_count, len(self.shows) - 1)
        self._show_count += 1
        # A caller may fail only the recheck, or fail every read.
        rc = self.show_rc if first_read else (self.recheck_rc or self.show_rc)
        return rc, self.shows[index], "unit query failed"

    def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        """Record the command and return its scripted result.

        An instance set on the class is not bound, so no module is passed.
        """
        self.calls.append(argv)
        if argv[0] == "journalctl":
            if self.journal_rc:
                return self.journal_rc, "", "journal unreadable"
            invocation = argv[-1].partition("=")[2]
            return 0, self.journals.get(invocation, ""), ""
        return self._show()

    @property
    def show_calls(self) -> list[list[str]]:
        """The recorded ``systemctl show`` calls, in order."""
        return [call for call in self.calls if call[0] == "systemctl"]

    @property
    def journal_calls(self) -> list[list[str]]:
        """The recorded ``journalctl`` calls, in order."""
        return [call for call in self.calls if call[0] == "journalctl"]


def test_logged_capacity_comes_from_the_current_invocation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The module reads the capacity that this start of the daemon logged."""
    commands = FakeCommands(
        Scripted(journals={"7c1d": "gm started\ntoken pool capacity 2\n"})
    )
    monkeypatch.setattr(basic.AnsibleModule, "run_command", commands)
    result = run_module(guildmaster_info, {"device": str(tmp_path / "guild")})
    assert result["active_state"] == "active", result
    assert result["logged_capacity"] == 2, result
    assert result["invocation_id"] == "7c1d", result
    assert result["invocation_changed"] is False, result
    assert result["main_pid"] == 812, result
    assert result["exec_main_status"] == 0, result
    assert result["device_present"] is False, result
    assert result["changed"] is False, "reading the pool changes nothing"
    assert commands.journal_calls[0][-1] == "_SYSTEMD_INVOCATION_ID=7c1d", (
        commands.calls
    )
    assert "--system" in commands.journal_calls[0], "only the system journal is read"
    assert len(commands.show_calls) == 2, "the invocation is re-read after the journal"


def test_the_module_reports_the_argv_evidence_fields(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The report carries the argv evidence the role verifies, even for a stopped unit."""
    commands = FakeCommands(
        Scripted(shows=(show_output(invocation="", active_state="failed"),))
    )
    monkeypatch.setattr(basic.AnsibleModule, "run_command", commands)
    result = run_module(guildmaster_info, {"device": str(tmp_path / "guild")})
    assert result["argv_capacity"] is None, result
    assert "failed and reports no InvocationID" in str(result["argv_error"]), result
    assert result["argv"] == [], result


def test_a_stopped_unit_has_no_logged_capacity(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Without an invocation there is no journal to read."""
    commands = FakeCommands(
        Scripted(shows=(show_output(invocation="", active_state="failed"),))
    )
    monkeypatch.setattr(basic.AnsibleModule, "run_command", commands)
    result = run_module(guildmaster_info, {"device": str(tmp_path / "guild")})
    assert result["logged_capacity"] is None, result
    assert not result["invocation_id"], result
    assert result["invocation_changed"] is False, result
    assert result["exec_main_status"] == 0, result
    assert len(commands.calls) == 1, "the journal is not queried"


def test_a_readable_journal_without_a_capacity_line_reports_no_capacity(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An expired start-up line leaves a null capacity, not a false reading."""
    commands = FakeCommands(
        Scripted(journals={"7c1d": "client 9 connected\nclient 9 closed\n"})
    )
    monkeypatch.setattr(basic.AnsibleModule, "run_command", commands)
    result = run_module(guildmaster_info, {"device": str(tmp_path / "guild")})
    assert result["logged_capacity"] is None, result
    assert result["invocation_id"] == "7c1d", "the invocation is still known"
    assert result["invocation_changed"] is False, (
        "a missing line is not a changed invocation"
    )


def test_capacity_from_a_replaced_invocation_is_withheld(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A restart during the observation invalidates the earlier evidence."""
    commands = FakeCommands(
        Scripted(
            shows=(show_output(invocation="7c1d"), show_output(invocation="9f2e")),
            journals={
                "7c1d": "token pool capacity 4\n",
                "9f2e": "token pool capacity 4\n",
            },
        )
    )
    monkeypatch.setattr(basic.AnsibleModule, "run_command", commands)
    result = run_module(guildmaster_info, {"device": str(tmp_path / "guild")})
    assert result["logged_capacity"] is None, "stale capacity must not be reported"
    assert result["invocation_id"] == "9f2e", "the final invocation is reported"
    assert result["invocation_changed"] is True, result
    assert [call[-1] for call in commands.journal_calls] == [
        "_SYSTEMD_INVOCATION_ID=7c1d"
    ], "only the observed invocation's journal is read"


def test_an_invocation_that_disappears_is_a_change(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A unit that stops during the observation has no running capacity."""
    commands = FakeCommands(
        Scripted(
            shows=(
                show_output(invocation="7c1d"),
                show_output(invocation="", active_state="inactive", main_pid="0"),
            ),
            journals={"7c1d": "token pool capacity 4\n"},
        )
    )
    monkeypatch.setattr(basic.AnsibleModule, "run_command", commands)
    result = run_module(guildmaster_info, {"device": str(tmp_path / "guild")})
    assert result["logged_capacity"] is None, result
    assert result["invocation_changed"] is True, result
    assert not result["invocation_id"], result


def test_the_post_query_state_wins_over_the_first_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A unit that stops after logging reports its final, stopped state."""
    commands = FakeCommands(
        Scripted(
            shows=(
                show_output(invocation="7c1d"),
                show_output(invocation="7c1d", active_state="inactive", main_pid="0"),
            ),
            journals={"7c1d": "token pool capacity 4\n"},
        )
    )
    monkeypatch.setattr(basic.AnsibleModule, "run_command", commands)
    result = run_module(guildmaster_info, {"device": str(tmp_path / "guild")})
    assert result["active_state"] == "inactive", "a stopped unit is not reported active"
    assert result["main_pid"] == 0, result
    assert result["logged_capacity"] == 4, "the invocation is unchanged"
    assert result["invocation_changed"] is False, result


def test_a_failed_recheck_query_fails_the_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed recheck is an error, not a silent missing capacity."""
    commands = FakeCommands(
        Scripted(journals={"7c1d": "token pool capacity 2\n"}, recheck_rc=1)
    )
    monkeypatch.setattr(basic.AnsibleModule, "run_command", commands)
    result = fail_module(guildmaster_info, {})
    assert "failed after journal query" in str(result["msg"]), result
    assert "unit query failed" in str(result["msg"]), result


def test_a_failed_unit_query_fails_the_module(monkeypatch: pytest.MonkeyPatch) -> None:
    """A unit that systemd cannot describe is an error, not an empty report."""
    monkeypatch.setattr(
        basic.AnsibleModule,
        "run_command",
        FakeCommands(Scripted(show_rc=1, recheck_rc=1)),
    )
    result = fail_module(guildmaster_info, {})
    assert "unit query failed" in str(result["msg"]), result
    assert "after journal query" not in str(result["msg"]), (
        "the first read's failure must not be labelled as the recheck"
    )


def test_an_unreadable_journal_fails_the_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A journal that cannot be read is an error, not a missing capacity."""
    commands = FakeCommands(Scripted(journal_rc=1))
    monkeypatch.setattr(basic.AnsibleModule, "run_command", commands)
    result = fail_module(guildmaster_info, {})
    assert "journal unreadable" in str(result["msg"]), result


def test_a_readable_user_journal_cannot_hide_the_system_journal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A caller who cannot read the system journal gets a failure, not null."""

    class UserJournalOnly(FakeCommands):
        """Answer as journalctl does for a caller without system-journal access."""

        def __call__(self, argv: list[str]) -> tuple[int, str, str]:
            """Fail a system-journal query; succeed silently on any other."""
            if argv[0] == "journalctl":
                self.calls.append(argv)
                if "--system" in argv:
                    return (
                        1,
                        "",
                        "No journal files were opened due to insufficient permissions.",
                    )
                return 0, "", ""
            return super().__call__(argv)

    monkeypatch.setattr(basic.AnsibleModule, "run_command", UserJournalOnly())
    result = fail_module(guildmaster_info, {})
    assert "insufficient permissions" in str(result["msg"]), result


def test_holders_are_found_by_descriptor_target(tmp_path: Path) -> None:
    """Only processes with a descriptor on the device are holders."""
    proc = tmp_path / "proc"
    device = tmp_path / "guild"
    for pid, target in (("40", device), ("7", tmp_path / "other"), ("12", device)):
        (proc / pid / "fd").mkdir(parents=True)
        (proc / pid / "fd" / "3").symlink_to(target)
    (proc / "self").mkdir()
    holders, complete = guildmaster_pool.device_holders(proc, device)
    assert holders == [12, 40], holders
    assert complete, "every process's descriptors were readable"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every descriptor table")
def test_unreadable_descriptors_make_the_holders_incomplete(tmp_path: Path) -> None:
    """A process whose descriptors cannot be read may be a hidden holder."""
    hidden = tmp_path / "proc" / "9" / "fd"
    hidden.mkdir(parents=True)
    hidden.chmod(0)
    try:
        holders, complete = guildmaster_pool.device_holders(
            tmp_path / "proc", tmp_path / "guild"
        )
    finally:
        hidden.chmod(0o700)
    assert holders == [], holders
    assert not complete, "an unreadable table leaves the answer incomplete"


def test_the_last_logged_capacity_wins() -> None:
    """A journal holding two start-ups reports the later capacity."""
    journal = "token pool capacity 4\nclient 3 connected\ntoken pool capacity 2\n"
    assert guildmaster_pool.logged_capacity(journal) == 2, journal
