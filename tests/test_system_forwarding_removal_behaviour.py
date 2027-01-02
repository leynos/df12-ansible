"""Removing a guard when its unit is idle, or nft cannot be asked.

The host is built by ``system_forwarding_host_fixtures``.
"""

from __future__ import annotations

import typing as typ

import pytest

if typ.TYPE_CHECKING:
    from system_forwarding_host_fixtures import Host

ON = {"system_ipv4_forwarding": True}
OFF = {"system_ipv4_forwarding": False}
DECLINED = {**ON, "system_ipv4_forwarding_guard": False}
MANAGED = (
    "libexec/restart-pending",
    "libexec/guard.py",
    "guard.nft",
    "units/df12-forward-guard.service",
)


def _files(host: Host) -> dict[str, str]:
    """Return the managed files present and what each holds."""
    return {
        name: (host.root / name).read_text(encoding="utf-8")
        for name in MANAGED
        if (host.root / name).exists()
    }


def _state(host: Host) -> tuple[str, bool]:
    """Return the forwarding value and whether the guard table is loaded."""
    return host.forwarding, (host.root / "table").exists()


def _idle_guard_without_rules(host: Host) -> None:
    """Install the guard, then have its unit fail and its rules file go."""
    host.converge(**ON)
    (host.root / "guard.nft").unlink()
    (host.root / "unit-down").touch()


def test_an_idle_guard_without_its_rules_file_still_loses_its_table(
    host: Host,
) -> None:
    """The unit says a table was loaded, and removing it reads no file."""
    _idle_guard_without_rules(host)

    host.converge(**OFF)

    assert _state(host) == ("0", False), "forwarding and the table must both go"
    assert _files(host) == {}, "the files must go"


def test_an_idle_guard_keeps_its_files_when_nft_fails(host: Host) -> None:
    """Forwarding goes off, and the files stay while the table may be loaded."""
    _idle_guard_without_rules(host)
    (host.root / "nft-fails").touch()
    before = _files(host)

    host.converge(succeeds=False, **OFF)

    assert _state(host) == ("0", True), "forwarding must be off"
    assert _files(host) == before, "the files must stay"


def test_a_declined_guard_is_switched_off_on_a_host_without_nft(host: Host) -> None:
    """A guard that was declined never needed nftables."""
    (host.root / "bin/nft").unlink()
    host.converge(**DECLINED)
    assert host.forwarding == "1", "declining the guard needs no nft"

    host.converge(**OFF)

    assert host.forwarding == "0", "forwarding must be off"
    assert _files(host) == {}, "the files must go"


@pytest.mark.parametrize("fault", ["nft-fails", "nft-garbled"])
def test_declining_the_guard_stops_early_when_the_tables_cannot_be_read(
    host: Host, fault: str
) -> None:
    """A listing that cannot be read is not a listing without the table."""
    host.converge(**ON)
    # The table outlived its rules file, so only the listing shows it.
    (host.root / "guard.nft").unlink()
    (host.root / fault).touch()
    before = _files(host)

    calls = host.converge(succeeds=False, **DECLINED)

    assert _state(host) == ("1", True), calls
    assert _files(host) == before, "nothing may be changed"
    assert not [call for call in calls if call.startswith("fake_")], calls
