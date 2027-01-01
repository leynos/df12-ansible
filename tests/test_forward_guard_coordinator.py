"""Hold the coordinator to its order, with a fake for each of its parts."""

from __future__ import annotations

import typing as typ

import pytest
from test_forward_guard_script import forward_guard


class FakeRuleset:
    """A ruleset whose listing can be made to fail."""

    def __init__(self, *, fails: bool = False, loaded: bool = False) -> None:
        """Start absent unless told otherwise."""
        self.fails = fails
        self.loaded = loaded
        self.calls: list[str] = []

    def is_loaded(self) -> bool:
        """Answer from the fake state, or fail as ``nft`` would."""
        self.calls.append("list")
        if self.fails:
            message = "nft could not list the ruleset"
            raise forward_guard.GuardError(message)
        return self.loaded

    def load(self, rules: object) -> str:
        """Accept any rules file."""
        self.calls.append("load")
        self.loaded = True
        return ""

    def remove(self) -> None:
        """Drop the table."""
        self.calls.append("remove")
        self.loaded = False


class FakeForwarding:
    """The forwarding value, with every write recorded."""

    def __init__(self, value: str) -> None:
        """Start with the given value."""
        self.value = value
        self.reads = 0
        self.writes: list[str] = []

    def read(self) -> str:
        """Return the value, counting the read."""
        self.reads += 1
        return self.value

    def set(self, value: str) -> None:
        """Record a write."""
        self.writes.append(value)
        self.value = value


def _guard(ruleset: FakeRuleset, forwarding: FakeForwarding) -> typ.Any:  # ruff: ignore[any-type] - file-loaded class
    """Build the coordinator over the two fakes."""
    return forward_guard.Guard(ruleset, forwarding, rules="guard.nft")


@pytest.mark.parametrize("command", ["load", "restore"])
def test_a_command_leaves_forwarding_off_when_the_listing_fails(
    command: str,
) -> None:
    """A guard that cannot be checked is treated as no guard."""
    forwarding = FakeForwarding("1")
    guard = _guard(FakeRuleset(fails=True), forwarding)

    with pytest.raises(forward_guard.GuardError):
        getattr(guard, command)()

    assert forwarding.value == "0", forwarding.writes


def test_a_failing_check_writes_nothing() -> None:
    """Only the commands turn forwarding off."""
    forwarding = FakeForwarding("1")

    with pytest.raises(forward_guard.GuardError):
        _guard(FakeRuleset(fails=True), forwarding).require_loaded()

    assert not forwarding.writes, "a query must not write"


def test_the_coordinator_keeps_the_order_on_and_off() -> None:
    """Off first, load and verify, then on; off before the table goes."""
    ruleset, forwarding = FakeRuleset(), FakeForwarding("1")
    guard = _guard(ruleset, forwarding)

    guard.enable()
    assert (forwarding.writes, ruleset.calls) == (["0", "1"], ["load", "list"]), (
        "off, load, verify, on"
    )

    guard.disable()
    ending = (forwarding.writes[-1], ruleset.calls[-1])
    assert ending == ("0", "remove"), "off before the table goes"


@pytest.mark.parametrize("value", ["0", "1"])
def test_the_forwarding_control_writes_and_reads_back(
    tmp_path: typ.Any,  # ruff: ignore[any-type] - pytest path
    value: str,
) -> None:
    """The real control writes only what differs."""
    path = tmp_path / "ip_forward"
    path.write_text("0\n", encoding="ascii")
    control = forward_guard.ForwardingControl(path)

    control.set(value)

    assert control.read() == value, "the value must be read back"
