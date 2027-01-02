"""Behaviour of `user_unit_memory` against a scripted manager and control group.

The module is run in process while `FakeManager` answers its `systemctl` calls
and holds the control group files. The tests require the kernel to hold the
manager's properties, a second run to change nothing, a unit that is not running
to be left alone, check mode to write nothing, a manager that does not answer to
leave the unit unchanged, and unsafe, foreign or overridden limits to be
refused.
"""

from __future__ import annotations

import typing as typ

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.buildlimits.plugins.modules import user_unit_memory
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.module_test_utils import (
    fail_module,
    run_module,
)
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.user_unit_fake import (
    PROPERTIES,
    UNIT,
    FakeManager,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeManager:
    """Supply a unit with limits that its control group does not hold.

    Returns
    -------
    FakeManager
        The double, answering the module's commands.
    """
    fake = FakeManager(tmp_path, ("infinity", "2000000001", "0"))
    monkeypatch.setattr(
        basic.AnsibleModule,
        "run_command",
        lambda _module, argv, **options: fake(argv, **options),
    )
    monkeypatch.setattr("os.sysconf", lambda _name: 4096)
    return fake


def test_the_kernel_is_made_to_hold_the_properties(manager: FakeManager) -> None:
    """The limits are written, the runtime drop-ins removed and reloaded."""
    result = run_module(user_unit_memory, manager.arguments())

    assert result["changed"] is True, "the change is reported"
    assert manager.kernel() == ["max", "1999998976", "0"], "the kernel holds the limits"
    assert not list(manager.control.iterdir()), "no runtime drop-in stays"
    assert manager.verbs() == ["show", "set-property", "daemon-reload", "show"], (
        "write, reload, then read again"
    )
    assert manager.calls[1] == [
        "set-property",
        "--runtime",
        UNIT,
        "MemoryHigh=infinity",
        "MemoryMax=2000000001",
        "MemorySwapMax=0",
    ], "the properties are written"


def test_a_second_run_changes_nothing(manager: FakeManager) -> None:
    """Page rounding is not a difference."""
    run_module(user_unit_memory, manager.arguments())
    manager.calls.clear()

    result = run_module(user_unit_memory, manager.arguments())

    assert result["changed"] is False, "nothing is left to do"
    assert manager.verbs() == ["show"], "only read"


def test_a_unit_that_is_not_running_is_left_alone(manager: FakeManager) -> None:
    """It has no control group to compare with."""
    manager.control_group = ""

    result = run_module(user_unit_memory, manager.arguments())

    assert (result["changed"], result["running"]) == (False, False), (
        "a stopped unit is unchanged"
    )
    assert manager.verbs() == ["show"], "only read"


def test_check_mode_reports_and_writes_nothing(manager: FakeManager) -> None:
    """The difference is a pending change."""
    result = run_module(user_unit_memory, manager.arguments(_ansible_check_mode=True))

    assert result["changed"] is True, "the change is pending"
    assert manager.kernel() == ["max", "max", "max"], "nothing is written"
    assert manager.verbs() == ["show"], "only read"


@pytest.mark.parametrize("check_mode", [True, False])
def test_a_manager_that_does_not_answer(manager: FakeManager, check_mode: bool) -> None:
    """Only check mode may pass without it."""
    manager.failing = "show"
    arguments = manager.arguments(_ansible_check_mode=check_mode)

    if check_mode:
        assert run_module(user_unit_memory, arguments)["changed"] is False, (
            "check mode passes"
        )
    else:
        assert "scripted show failure" in str(
            fail_module(user_unit_memory, arguments)["msg"]
        ), "the failure is reported"


@pytest.mark.parametrize("name", PROPERTIES)
def test_a_runtime_limit_set_by_somebody_else_is_kept(
    manager: FakeManager, name: str
) -> None:
    """The module names it and writes nothing."""
    manager.control.mkdir(parents=True)
    foreign = manager.control / f"50-{name}.conf"
    foreign.write_text("theirs")

    result = fail_module(user_unit_memory, manager.arguments())

    assert str(foreign) in str(result["msg"]), "the file is named"
    assert foreign.read_text() == "theirs", "left as it was"
    assert manager.verbs() == ["show"], "nothing is written"


@pytest.mark.parametrize("held", [2_000_000_001, 3_000_000_000])
def test_a_limit_the_unit_does_not_fit_is_not_written(
    manager: FakeManager, held: int
) -> None:
    """Writing it would have the kernel kill inside the unit."""
    (manager.group / "memory.stat").write_text(f"anon {held}\nshmem 0\n")

    result = fail_module(user_unit_memory, manager.arguments())

    assert "would kill inside it" in str(result["msg"]), "the fit is the reason"
    assert manager.verbs() == ["show"], "nothing is written"


def test_the_limit_the_server_must_fit_is_the_rounded_one(
    manager: FakeManager,
) -> None:
    """The kernel holds whole pages, here fewer bytes than were asked for."""
    manager.limits["MemoryMax"] = "4097"
    (manager.group / "memory.stat").write_text("anon 4096\nshmem 0\n")

    result = fail_module(user_unit_memory, manager.arguments())

    assert "would kill inside it" in str(result["msg"]), "the fit is the reason"
    assert manager.verbs() == ["show"], "nothing is written"


def test_a_failed_write_leaves_no_runtime_drop_in(manager: FakeManager) -> None:
    """Whatever the call wrote is removed even when it reports failure."""
    manager.failing = "set-property"

    result = fail_module(user_unit_memory, manager.arguments())

    assert "set-property failed" in str(result["msg"]), "the failure is reported"
    assert not list(manager.control.iterdir()), "no runtime drop-in stays"
    assert manager.verbs() == ["show", "set-property", "daemon-reload"], (
        "the manager is reloaded"
    )


def test_a_failed_reload_leaves_no_runtime_drop_in(manager: FakeManager) -> None:
    """The drop-ins go before the reload, so its failure cannot keep them."""
    manager.failing = "daemon-reload"

    result = fail_module(user_unit_memory, manager.arguments())

    assert "daemon-reload failed" in str(result["msg"]), "the failure is reported"
    assert not list(manager.control.iterdir()), "no runtime drop-in stays"


def test_a_kernel_that_still_differs_fails(manager: FakeManager) -> None:
    """A write that did not reach the control group is not reported as done."""
    manager.writes_kernel = False

    result = fail_module(user_unit_memory, manager.arguments())

    assert "still does not hold MemoryMax, MemorySwapMax" in str(result["msg"]), (
        "the stale limits are named"
    )
    assert not list(manager.control.iterdir()), "no runtime drop-in stays"


def test_a_missing_control_group_fails(manager: FakeManager) -> None:
    """A wrong root must not read as an unlimited unit."""
    result = fail_module(
        user_unit_memory, manager.arguments(cgroup_root="/nonexistent")
    )

    assert "control group of example.service is missing" in str(result["msg"]), (
        "the group is named"
    )


@pytest.mark.parametrize(
    ("obstacle", "expected"),
    [
        ("held", "would kill inside it"),
        ("foreign", "50-MemoryMax.conf"),
        ("group", "is missing"),
    ],
)
def test_check_mode_reports_what_would_stop_the_change(
    manager: FakeManager, obstacle: str, expected: str
) -> None:
    """A manager that answers leaves check mode nothing to excuse."""
    match obstacle:
        case "held":
            (manager.group / "memory.stat").write_text("anon 3000000000\nshmem 0\n")
        case "foreign":
            manager.control.mkdir(parents=True)
            (manager.control / "50-MemoryMax.conf").write_text("theirs")
        case _:
            manager.control_group = "/app.slice/gone.service"

    result = fail_module(user_unit_memory, manager.arguments(_ansible_check_mode=True))

    assert expected in str(result["msg"]), "the reason is reported"
    assert manager.verbs() == ["show"], "nothing is written"


def test_a_missing_memory_stat_fails(manager: FakeManager) -> None:
    """A fit that cannot be verified is not assumed."""
    (manager.group / "memory.stat").unlink()

    result = fail_module(user_unit_memory, manager.arguments())

    assert "memory.stat is absent" in str(result["msg"]), "the file is named"
    assert manager.verbs() == ["show"], "nothing is written"


def test_both_causes_survive_a_failed_reload(manager: FakeManager) -> None:
    """The reload's failure must not hide why the write failed."""
    manager.failing = "set-property daemon-reload"

    message = str(fail_module(user_unit_memory, manager.arguments())["msg"])

    assert "set-property failed" in message, message
    assert "daemon-reload failed" in message, message


def test_an_overridden_request_fails(manager: FakeManager) -> None:
    """The property, both values and the drop-ins are named."""
    manager.limits["MemoryMax"] = "infinity"
    manager.drop_ins = "/a/20-memory.conf /b/50-MemoryMax.conf"
    arguments = manager.arguments(expected={"MemoryMax": "4G"})

    message = str(fail_module(user_unit_memory, arguments)["msg"])

    for named in ("MemoryMax", "4294967296", "infinity", manager.drop_ins):
        assert named in message, message
    assert manager.verbs() == ["show"], "nothing is written"


def test_a_request_overridden_during_the_write_fails(manager: FakeManager) -> None:
    """The reload after the write can load somebody else's newer setting."""
    manager.limits["MemoryMax"] = str(4 * 1024**3)
    manager.loaded_by_reload = {"MemoryMax": "infinity"}
    arguments = manager.arguments(expected={"MemoryMax": "4G"})

    message = str(fail_module(user_unit_memory, arguments)["msg"])

    assert "overrides the request" in message, message


def test_the_result_states_what_was_verified_after_the_write(
    manager: FakeManager,
) -> None:
    """The reload after the write can load a setting the plan did not see."""
    manager.loaded_by_reload = {"OOMPolicy": "continue"}

    result = run_module(user_unit_memory, manager.arguments())

    effective = typ.cast("dict[str, str]", result["effective"])
    assert effective["OOMPolicy"] == "continue", "the later reading is reported"


def test_a_throttle_above_the_ceiling_is_refused_before_anything(
    manager: FakeManager,
) -> None:
    """The kernel would reach the ceiling first and never throttle."""
    arguments = manager.arguments(expected={"MemoryHigh": "2G", "MemoryMax": "1G"})

    message = str(fail_module(user_unit_memory, arguments)["msg"])

    assert message == (
        "MemoryHigh (2147483648 bytes) is above MemoryMax (1073741824 bytes), so "
        "the kernel would reach the ceiling first and never throttle"
    ), message
    assert not manager.verbs(), "nothing is asked or written"


@pytest.mark.parametrize(
    "expected",
    [
        {"MemoryHigh": "4G"},
        {"MemoryHigh": "infinity", "MemoryMax": "1G"},
        {"MemoryHigh": "4G", "MemoryMax": "infinity"},
        {"MemoryHigh": "1G", "MemoryMax": "1024M"},
    ],
    ids=["ceiling-unset", "throttle-unlimited", "ceiling-unlimited", "equal"],
)
def test_limits_that_can_still_throttle_are_accepted(
    manager: FakeManager, expected: dict[str, str]
) -> None:
    """An unset or unlimited value limits nothing, and equal values are allowed."""
    arguments = manager.arguments(expected=expected, plan_only=True)

    run_module(user_unit_memory, arguments)


def test_a_request_in_force_is_not_an_override(manager: FakeManager) -> None:
    """Sizes and page rounding are compared as the kernel holds them."""
    manager.limits["MemoryMax"] = str(4 * 1024**3)
    expected = {"MemoryMax": "4G", "MemorySwapMax": 0, "OOMPolicy": "stop"}

    result = run_module(user_unit_memory, manager.arguments(expected=expected))

    effective = typ.cast("dict[str, str]", result["effective"])
    assert effective["MemoryMax"] == str(4 * 1024**3), "stated"


@pytest.mark.parametrize("expected", [{"CPUQuota": "1"}, {"MemoryMax": "4GB"}])
def test_a_request_that_cannot_be_compared_fails(
    manager: FakeManager, expected: dict[str, str]
) -> None:
    """An unknown property or size is reported, not ignored."""
    result = fail_module(user_unit_memory, manager.arguments(expected=expected))

    assert next(iter(expected)) in str(result["msg"]), "the property is named"


def test_a_plan_writes_nothing_and_reports_a_stale_manager(
    manager: FakeManager,
) -> None:
    """The role decides its reload from the plan."""
    manager.stale = "yes"

    result = run_module(user_unit_memory, manager.arguments(plan_only=True))

    assert (result["changed"], result["reload_needed"]) == (True, True), "reported"
    assert manager.verbs() == ["show"], "only read"


def test_a_plan_checks_the_requested_limit(manager: FakeManager) -> None:
    """The fit is checked before anything loads the new limit."""
    manager.limits["MemoryMax"] = "infinity"
    (manager.group / "memory.stat").write_text("anon 3000000000\nshmem 0\n")
    arguments = manager.arguments(expected={"MemoryMax": "2G"}, plan_only=True)

    message = str(fail_module(user_unit_memory, arguments)["msg"])

    assert "would kill inside it" in message, message


def test_a_plan_needs_the_manager(manager: FakeManager) -> None:
    """Only check mode may pass without an answer."""
    manager.failing = "show"

    result = fail_module(user_unit_memory, manager.arguments(plan_only=True))

    assert "scripted show failure" in str(result["msg"]), "reported"


@pytest.mark.parametrize("name", ["memory.max", "memory.stat"])
def test_a_control_group_file_that_cannot_be_read_fails(
    manager: FakeManager, name: str
) -> None:
    """The module reports it instead of raising."""
    (manager.group / name).unlink()
    (manager.group / name).mkdir()

    result = fail_module(user_unit_memory, manager.arguments())

    assert name in str(result["msg"]), "the unreadable file is named"
