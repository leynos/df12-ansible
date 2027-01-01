"""Tests for the user_unit_memory module."""

from __future__ import annotations

import typing as typ

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.buildlimits.plugins.modules import user_unit_memory
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.module_test_utils import (
    fail_module,
    run_module,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

UNIT = "example.service"
FILES = ("memory.high", "memory.max", "memory.swap.max")
PROPERTIES = ("MemoryHigh", "MemoryMax", "MemorySwapMax")


class FakeManager:
    """A systemd 257 user manager with one running unit.

    Its properties are already those of a reloaded drop-in, and only
    `set-property` writes the control group.
    """

    def __init__(self, tmp_path: Path, limits: tuple[str, str, str]) -> None:
        """Run the unit without kernel limits, with *limits* as properties."""
        self.limits = dict(zip(PROPERTIES, limits, strict=True))
        self.cgroups = tmp_path / "cgroup"
        self.group = self.cgroups / "app.slice" / UNIT
        self.group.mkdir(parents=True)
        (self.group / "memory.stat").write_text("anon 4096\nshmem 0\n")
        for name in FILES:
            (self.group / name).write_text("max\n")
        self.runtime = tmp_path / "run"
        self.control = self.runtime / f"systemd/user.control/{UNIT}.d"
        self.calls: list[list[str]] = []
        self.control_group = f"/app.slice/{UNIT}"
        self.failing = ""
        self.writes_kernel = True
        self.stale = "no"
        self.drop_ins = ""

    def __call__(
        self, argv: list[str], *, environ_update: dict[str, str]
    ) -> tuple[int, str, str]:
        """Answer one `systemctl --user` call."""
        assert environ_update == {"XDG_RUNTIME_DIR": str(self.runtime)}, (
            "the call names the manager"
        )
        verb = argv[2]
        self.calls.append(argv[2:])
        if verb == "set-property":
            self._set(argv[5:])
        if verb in self.failing.split():
            return 1, "", f"scripted {verb} failure"
        lines = [f"ControlGroup={self.control_group}", "OOMPolicy=stop"]
        lines += [f"NeedDaemonReload={self.stale}", f"DropInPaths={self.drop_ins}"]
        lines += [f"{name}={value}" for name, value in self.limits.items()]
        return 0, "\n".join(lines) + "\n", ""

    def _set(self, assignments: list[str]) -> None:
        """Write the runtime drop-ins and, unless told not to, the kernel."""
        self.control.mkdir(parents=True, exist_ok=True)
        for assignment, file_name in zip(assignments, FILES, strict=True):
            name, value = assignment.split("=")
            (self.control / f"50-{name}.conf").write_text(assignment)
            if self.writes_kernel:
                # The kernel prints max from its page counter's ceiling up.
                ceiling = (2**63 - 1) // 4096
                unlimited = value == "infinity" or int(value) // 4096 >= ceiling
                held = "max" if unlimited else str(int(value) // 4096 * 4096)
                (self.group / file_name).write_text(held + "\n")

    def arguments(self, **extra: object) -> dict[str, object]:
        """Return the module's arguments."""
        return {
            "name": UNIT,
            "runtime_dir": str(self.runtime),
            "cgroup_root": str(self.cgroups),
            **extra,
        }

    def kernel(self) -> list[str]:
        """Return the control group's limits."""
        return [(self.group / name).read_text().strip() for name in FILES]

    def verbs(self) -> list[str]:
        """Return the `systemctl` verbs called, in order."""
        return [call[0] for call in self.calls]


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


def test_a_request_in_force_is_not_an_override(manager: FakeManager) -> None:
    """Sizes and page rounding are compared as the kernel holds them."""
    manager.limits["MemoryMax"] = str(4 * 1024**3)
    expected = {"MemoryMax": "4G", "MemorySwapMax": 0, "OOMPolicy": "stop"}

    result = run_module(user_unit_memory, manager.arguments(expected=expected))

    assert result["effective"]["MemoryMax"] == str(4 * 1024**3), "stated"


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
