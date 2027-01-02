"""A `set-property` write that was killed part way is finished later.

The `user_unit_memory` module is run against `FakeManager` and killed at points
inside its write. The tests require the next run to remove only the runtime
drop-ins that hold the recorded values, and to say that it did. The record and
drop-in parsers of `limit_write` are tested here too.
"""

from __future__ import annotations

import json
import pathlib
import stat
import typing as typ

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.buildlimits.plugins.module_utils.limit_write import (
    is_recorded_write,
    recorded_values,
)
from ansible_collections.df12.buildlimits.plugins.modules import user_unit_memory
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.module_test_utils import (
    fail_module,
    run_module,
)
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.user_unit_fake import (
    PROPERTIES,
    UNIT,
    FakeManager,
    Killed,
    set_property_file,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

GIB = 1024**3
BOUND = (str(3 * GIB), str(4 * GIB), "0")
UNBOUND = ("infinity", "infinity", "infinity")
# After the write, between the removal and the reload, and after the reload
# while the record is still there.
KILLS = ["set-property", "before-daemon-reload", "daemon-reload"]


@pytest.fixture
def manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeManager:
    """Supply a unit whose drop-in bounds it and whose control group does not.

    Returns
    -------
    FakeManager
        The double, answering the module's commands.
    """
    fake = FakeManager(tmp_path, BOUND)
    monkeypatch.setattr(
        basic.AnsibleModule,
        "run_command",
        lambda _module, argv, **options: fake(argv, **options),
    )
    monkeypatch.setattr("os.sysconf", lambda _name: 4096)
    return fake


def _kill(manager: FakeManager, at: str) -> None:
    """Run the module and kill it at *at*, then forget its calls."""
    manager.killed_at = at
    with pytest.raises(Killed):
        run_module(user_unit_memory, manager.arguments())
    manager.calls.clear()


def _bounds(manager: FakeManager, limits: tuple[str, str, str]) -> None:
    """Have the reloaded drop-in bound the unit with *limits*."""
    manager.limits = dict(zip(PROPERTIES, limits, strict=True))


def _kernel(limits: tuple[str, str, str]) -> list[str]:
    """Return *limits* as the kernel prints them."""
    return ["max" if value == "infinity" else value for value in limits]


@pytest.mark.parametrize(
    "limits",
    [UNBOUND, (str(3 * GIB), str(6 * GIB), "0")],
    ids=["withdrawal", "changed-limit"],
)
@pytest.mark.parametrize("at", KILLS)
def test_a_killed_write_is_finished_before_the_next_change(
    manager: FakeManager, at: str, limits: tuple[str, str, str]
) -> None:
    """The limits the module wrote do not stay in force unmanaged."""
    _kill(manager, at)
    _bounds(manager, limits)

    result = run_module(user_unit_memory, manager.arguments())

    assert result["changed"] is True, "reported"
    assert manager.kernel() == _kernel(limits), "the kernel follows the drop-in"
    assert not list(manager.control.glob("*.conf")), "no runtime drop-in stays"
    assert not manager.record.exists(), "the record goes with them"


def test_the_record_holds_what_is_about_to_be_written(manager: FakeManager) -> None:
    """It is private, and there before the runtime drop-ins."""
    _kill(manager, "before-set-property")

    assert not list(manager.control.glob("*.conf")), "nothing is written yet"
    assert stat.S_IMODE(manager.record.stat().st_mode) == 0o600, "private"
    written = {"unit": UNIT, "values": dict(zip(PROPERTIES, BOUND, strict=True))}
    assert json.loads(manager.record.read_text()) == written, "the exact values"


@pytest.mark.parametrize(
    "limits",
    [UNBOUND, (str(3 * GIB), str(6 * GIB), "0")],
    ids=["withdrawal", "changed-limit"],
)
def test_an_owners_value_set_after_the_kill_survives(
    manager: FakeManager, limits: tuple[str, str, str]
) -> None:
    """Only a file with the recorded value is the module's."""
    _kill(manager, "set-property")
    theirs = manager.control / "50-MemoryMax.conf"
    text = set_property_file("MemoryMax", str(8 * GIB))
    theirs.write_text(text)
    manager.load()
    _bounds(manager, limits)
    arguments = manager.arguments(expected={"MemoryMax": limits[1]})

    message = str(fail_module(user_unit_memory, arguments)["msg"])

    assert "MemoryMax" in message, message
    assert theirs.read_text() == text, "left as it was"
    assert list(manager.control.glob("*.conf")) == [theirs], "ours are gone"


def test_the_same_value_set_again_cannot_be_told_apart(
    manager: FakeManager,
) -> None:
    """Pin an accepted limit: an owner's file equal to ours is taken for ours.

    `set-property` writes the same text whoever calls it, so a value the owner
    sets after the kill, equal to the recorded one, is removed with the module's
    own drop-ins. The owner sets it again afterwards, or uses a persistent
    drop-in.
    """
    _kill(manager, "set-property")
    theirs = manager.control / "50-MemoryMax.conf"
    theirs.write_text(set_property_file("MemoryMax", BOUND[1]))
    manager.load()
    _bounds(manager, UNBOUND)

    run_module(user_unit_memory, manager.arguments())

    assert not theirs.exists(), "removed as the module's own"
    assert manager.kernel() == _kernel(UNBOUND), "and no longer in force"


@pytest.mark.parametrize(
    ("at", "removed"), [("set-property", 3), ("before-daemon-reload", 0)]
)
def test_a_run_that_finishes_a_write_warns_of_what_it_removed(
    manager: FakeManager, monkeypatch: pytest.MonkeyPatch, at: str, removed: int
) -> None:
    """The log names the unit and counts the runtime drop-ins."""
    warnings: list[str] = []
    monkeypatch.setattr(
        basic.AnsibleModule, "warn", lambda _module, text: warnings.append(text)
    )
    _kill(manager, at)

    run_module(user_unit_memory, manager.arguments())

    (warning,) = warnings
    assert UNIT in warning, warning
    assert f"removes {removed} runtime drop-in(s)" in warning, warning


@pytest.mark.parametrize(
    "text",
    [
        "{",
        "[]",
        json.dumps({"unit": "other.service", "values": {}}),
        json.dumps({"unit": UNIT, "values": {"MemoryMax": "1"}}),
        json.dumps({"unit": UNIT, "values": dict.fromkeys(PROPERTIES, 1)}),
    ],
)
def test_a_malformed_record_is_not_ownership(manager: FakeManager, text: str) -> None:
    """The module names the file and touches nothing."""
    _kill(manager, "set-property")
    manager.record.write_text(text)
    before = sorted(manager.control.glob("*.conf"))

    message = str(fail_module(user_unit_memory, manager.arguments())["msg"])

    assert str(manager.record) in message, message
    assert sorted(manager.control.glob("*.conf")) == before, "nothing is removed"
    assert manager.record.read_text() == text, "the record stays"
    assert manager.verbs() == ["show"], "nothing is written"


@pytest.mark.parametrize(
    "mode", [{"plan_only": True}, {"_ansible_check_mode": True}], ids=["plan", "check"]
)
def test_a_run_that_only_reads_reports_the_unfinished_write(
    manager: FakeManager, monkeypatch: pytest.MonkeyPatch, mode: dict[str, object]
) -> None:
    """It says so and writes nothing."""
    warnings: list[str] = []
    monkeypatch.setattr(
        basic.AnsibleModule, "warn", lambda _module, text: warnings.append(text)
    )
    _kill(manager, "set-property")
    record = manager.record.read_text()

    result = run_module(user_unit_memory, manager.arguments(**mode))

    assert result["changed"] is True, "reported"
    assert "unfinished" in " ".join(warnings), "and said"
    assert len(list(manager.control.glob("*.conf"))) == 3, "nothing is removed"
    assert manager.record.read_text() == record, "nor the record"
    assert manager.verbs() == ["show"], "only read"


@pytest.mark.parametrize(
    ("failing", "left"), [("set-property", False), ("daemon-reload", True)]
)
def test_the_record_goes_only_once_the_reload_has_succeeded(
    manager: FakeManager, failing: str, left: bool
) -> None:
    """A failed write cleans up; a failed reload leaves the record."""
    manager.failing = failing

    fail_module(user_unit_memory, manager.arguments())

    assert manager.record.exists() is left, "the record marks unfinished work"


@pytest.mark.parametrize(
    ("body", "ours"),
    [
        ("[Service]\nMemoryMax=4\n", True),
        ("# comment\n\n[Service]\nMemoryMax=4\n", True),
        ("[Service]\nMemoryMax=5\n", False),
        ("[Service]\nMemoryMax=4\nMemoryHigh=1\n", False),
        ("MemoryMax=4\n", False),
        ("", False),
    ],
)
def test_ownership_needs_exactly_the_recorded_value(body: str, ours: bool) -> None:
    """Anything more or different in the file is somebody else's."""
    assert is_recorded_write("MemoryMax", body, {"MemoryMax": "4"}) is ours, body


def test_a_well_formed_record_is_read() -> None:
    """The unit and one string for each limit."""
    values = dict.fromkeys(PROPERTIES, "1")

    text = json.dumps({"unit": UNIT, "values": values})

    assert recorded_values(text, UNIT) == values, "read back"


@pytest.mark.parametrize("operation", ["unlink", "exists"])
def test_a_drop_in_that_cannot_be_handled_is_named(
    manager: FakeManager, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    """The failure is the module's own, and the record waits for the next run."""
    original = getattr(pathlib.Path, operation)

    def _denied(path: pathlib.Path, *args: object, **kwargs: object) -> object:
        """Refuse the operation on a memory drop-in, and no other."""
        if path.name.startswith("50-Memory"):
            msg = "Permission denied"
            raise PermissionError(msg)
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(pathlib.Path, operation, _denied)
        message = str(fail_module(user_unit_memory, manager.arguments())["msg"])

    assert "50-MemoryHigh.conf: Permission denied" in message, message
    records = list(manager.runtime.glob("df12-buildlimits/*.json"))
    # Only the removal happens after the write has been recorded.
    assert len(records) == (operation == "unlink"), records
