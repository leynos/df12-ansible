"""Run the system role's live forwarding path against recording stand-ins.

The host is built by ``system_forwarding_host_fixtures``.
"""

from __future__ import annotations

import typing as typ

import pytest

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from system_forwarding_host_fixtures import Host


def _position(calls: list[str], *fragments: str) -> int:
    """Index of the one call holding every fragment."""
    found = [i for i, call in enumerate(calls) if all(f in call for f in fragments)]
    assert len(found) == 1, f"expected one call with {fragments}: {calls}"
    return found[0]


def test_the_guard_is_verified_before_forwarding_is_on(host: Host) -> None:
    """Install, then let the unit load, verify and enable."""
    calls = host.converge(system_ipv4_forwarding=True)

    installed = _position(calls, "fake_package", "nftables")
    started = _position(calls, "fake_systemd", "df12-forward-guard", "restarted")
    loaded = _position(calls, "nft -f forwarding=0")
    assert installed < started < loaded, calls
    assert host.forwarding == "1", "forwarding must be on"
    assert (host.root / "table").exists(), "the guard table must be loaded"
    assert not list((host.root / "sysctl.d").iterdir()), "no sysctl.d file"


def test_a_second_run_leaves_the_running_unit_alone(host: Host) -> None:
    """Nothing changed, so nothing is restarted."""
    host.converge(system_ipv4_forwarding=True)

    calls = host.converge(system_ipv4_forwarding=True)

    _position(calls, "fake_systemd", "('state', 'started')")
    assert not [call for call in calls if "restarted" in call], calls


@pytest.mark.parametrize("enabled", [False, True], ids=["fresh", "enabled"])
def test_check_mode_changes_nothing_on_the_host(host: Host, enabled: bool) -> None:
    """A dry run starts no unit, loads no table and writes no value."""
    if enabled:
        host.converge(system_ipv4_forwarding=True)
    before = (host.forwarding, (host.root / "table").exists())
    (host.root / "calls.log").write_text("", encoding="utf-8")

    result = host.harness.check(host.variables(system_ipv4_forwarding=True))

    assert result.is_successful(), result
    assert host.calls == [], "no recorder or nft call may be made"
    assert (host.forwarding, (host.root / "table").exists()) == before, "unchanged"


def test_forwarding_is_off_before_the_guard_is_removed(host: Host) -> None:
    """Rolling back never leaves the host forwarding without the drop table."""
    host.converge(system_ipv4_forwarding=True)

    calls = host.converge(system_ipv4_forwarding=False)

    removals = [call for call in calls if call.startswith("nft add")]
    assert removals, calls
    assert all(call.endswith("forwarding=0") for call in removals), calls
    assert (host.forwarding, (host.root / "table").exists()) == ("0", False), calls
    assert not (host.root / "guard.nft").exists(), "the rules must be removed"


def test_declining_the_guard_later_removes_the_old_table(host: Host) -> None:
    """A host that starts routing must not keep a stale drop table."""
    host.converge(system_ipv4_forwarding=True)

    host.converge(system_ipv4_forwarding=True, system_ipv4_forwarding_guard=False)

    assert (host.forwarding, (host.root / "table").exists()) == ("1", False), (
        "forwarding stays on without the table"
    )
    assert not (host.root / "guard.nft").exists(), "the rules must be removed"


def test_forwarding_stays_off_and_the_run_fails_without_a_guard(host: Host) -> None:
    """Rules that will not load stop the run."""
    (host.root / "bad-rules").touch()

    host.converge(succeeds=False, system_ipv4_forwarding=True)

    assert host.forwarding == "0", "forwarding must be off"
    assert not (host.root / "table").exists(), "no table was loaded"


@pytest.mark.parametrize("changes", [True, False], ids=["changed", "unchanged"])
def test_redirect_settings_are_reported_only_when_they_change(
    make_forwarding_host: cabc.Callable[..., Host], *, changes: bool
) -> None:
    """The role reports what forwarding did to the redirect settings."""
    host = make_forwarding_host("system_ipv4_forwarding_report")
    # The control stands in for a setting that moves with forwarding.
    read = ["cat", str(host.root / "ip_forward")] if changes else ["echo", "same"]

    host.converge(
        system_ipv4_forwarding=True, system_ipv4_forwarding_redirect_command=read
    )

    outcomes = host.harness.read_outcomes()
    assert outcomes is not None, "the report must be recorded"
    report = typ.cast("dict[str, object]", outcomes["system_ipv4_forwarding_report"])
    if changes:
        assert report["msg"] == {"before": ["0"], "after": ["1"]}, report
    else:
        assert report.get("skipped"), report


def test_a_guard_declined_without_apply_is_removed_by_the_next_run(
    host: Host,
) -> None:
    """The stopped unit cannot put back the table the run removes."""
    host.converge(system_ipv4_forwarding=True)
    declined = {"system_ipv4_forwarding_guard": False}
    host.converge(
        system_ipv4_forwarding=True, system_ipv4_forwarding_apply=False, **declined
    )

    calls = host.converge(system_ipv4_forwarding=True, **declined)

    stopped = _position(calls, "fake_systemd", "('state', 'stopped')")
    started = _position(calls, "fake_systemd", "('state', 'restarted')")
    assert stopped < started, calls
    assert (host.forwarding, (host.root / "table").exists()) == ("1", False), calls
    assert not (host.root / "guard.nft").exists(), "the rules must be removed"


def test_switching_off_without_apply_leaves_the_live_guard_alone(
    host: Host,
) -> None:
    """A running guard is neither stopped nor changed by such a run."""
    host.converge(system_ipv4_forwarding=True)

    calls = host.converge(
        system_ipv4_forwarding=False, system_ipv4_forwarding_apply=False
    )

    assert calls == [], "no unit, package or nft call may be made"
    assert (host.forwarding, (host.root / "table").exists()) == ("1", True), calls
    assert (host.root / "guard.nft").exists(), "the rules must stay"


def test_a_declined_table_goes_even_when_its_rules_file_is_gone(
    host: Host,
) -> None:
    """The loaded table, not only the file, says there is a guard to remove."""
    host.converge(system_ipv4_forwarding=True)
    (host.root / "guard.nft").unlink()

    host.converge(system_ipv4_forwarding=True, system_ipv4_forwarding_guard=False)

    assert (host.forwarding, (host.root / "table").exists()) == ("1", False), (
        "forwarding stays on without the table"
    )
