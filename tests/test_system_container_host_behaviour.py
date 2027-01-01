"""Exercise the system role's rootless kind and IPv4 forwarding tasks.

The host is built by ``system_container_host_fixtures``; nothing here loads a
module, changes a sysctl or touches nftables.

Whether a real boot orders the guard before ``sysctl.d`` is an operator check
described in ``docs/users-guide.md``.

Run with::

    make test
"""

from __future__ import annotations

import json
import typing as typ

import yaml
from system_container_host_fixtures import MODULES, ROLE_DIR

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from system_container_host_fixtures import Host


def _managed(host: Host) -> list[str]:
    """Return the managed files present, relative to the tree."""
    names = (
        "modules-load.conf",
        "libexec/guard.py",
        "guard.nft",
        "units/df12-forward-guard.service",
    )
    return [name for name in names if (host.root / name).exists()]


def test_the_role_entry_point_includes_both_task_files() -> None:
    """The fixture writes its own entry point, so hold the real one to it."""
    tasks = yaml.safe_load((ROLE_DIR / "tasks/main.yml").read_text(encoding="utf-8"))

    included = [task.get("ansible.builtin.include_tasks") for task in tasks]

    assert "rootless_kind.yml" in included, included
    assert "ipv4_forwarding.yml" in included, included


def test_nothing_is_managed_by_default(
    make_container_host: cabc.Callable[..., Host],
) -> None:
    """A host that asks for neither feature is left alone."""
    host = make_container_host()

    result = host.harness.converge(host.variables())

    assert result.is_successful(), result
    assert result.changed_count == 0, "the defaults must change nothing"
    assert _managed(host) == [], "no managed file may appear"
    assert host.loaded == [], "no module may be loaded"


def test_prerequisites_persist_all_modules_and_load_only_missing(
    tmp_path: Path,
    make_container_host: cabc.Callable[..., Host],
) -> None:
    """Built-in and loaded modules are accepted; a second run changes nothing."""
    host = make_container_host()
    (tmp_path / "sys-module/ip6_tables").mkdir()

    host.harness.idempotence(host.variables(system_rootless_kind_prerequisites=True))

    listed = (tmp_path / "modules-load.conf").read_text().splitlines()[1:]
    assert listed == list(MODULES), "every module must load at boot"
    assert host.loaded == ["iptable_nat", "ip6table_nat"], (
        "only absent, loadable modules may be loaded"
    )


def test_a_module_the_kernel_lacks_fails_before_writing(
    tmp_path: Path,
    make_container_host: cabc.Callable[..., Host],
) -> None:
    """A missing capability stops the run without half-configuring the host."""
    host = make_container_host()
    (tmp_path / "bin/missing-ip6table_nat").touch()

    result = host.harness.converge(
        host.variables(system_rootless_kind_prerequisites=True)
    )

    assert not result.is_successful(), result
    assert _managed(host) == [], "nothing may be written"
    assert host.loaded == [], "nothing may be loaded"


def test_check_mode_loads_and_writes_nothing(
    make_container_host: cabc.Callable[..., Host],
) -> None:
    """A dry run reports the pending work only."""
    host = make_container_host()

    result = host.harness.check(
        host.variables(
            system_rootless_kind_prerequisites=True, system_ipv4_forwarding=True
        )
    )

    assert result.is_successful(), result
    assert result.changed_count > 0, "check mode must report the pending change"
    assert _managed(host) == [], "check mode must not write"
    assert host.loaded == [], "check mode must not load modules"


def test_forwarding_arrives_with_its_guard_and_leaves_cleanly(
    tmp_path: Path,
    make_container_host: cabc.Callable[..., Host],
) -> None:
    """Enabling writes drop-in and guard; disabling removes only those."""
    host = make_container_host()

    host.harness.idempotence(host.variables(system_ipv4_forwarding=True))

    assert _managed(host) == [
        "libexec/guard.py",
        "guard.nft",
        "units/df12-forward-guard.service",
    ], "forwarding must come with its guard"
    assert list((tmp_path / "sysctl.d").iterdir()) == [
        tmp_path / "sysctl.d/10-foreign.conf"
    ], "systemd-sysctl must not be able to enable forwarding without the guard"
    unit = (tmp_path / "units/df12-forward-guard.service").read_text().splitlines()
    for directive in (
        "DefaultDependencies=no",
        "After=local-fs.target systemd-modules-load.service systemd-sysctl.service",
        "Before=network-pre.target shutdown.target",
        "WantedBy=sysinit.target",
        "Restart=always",
    ):
        assert directive in unit, f"the guard must hold at boot: {directive}"
    for action, prefix in (
        ("on", "ExecStartPre="),
        ("watch", "ExecStart="),
        ("off", "ExecStopPost="),
    ):
        command = next(line for line in unit if line.startswith(prefix))
        assert f"guard.py {action} " in command, command
        assert f"--rules {tmp_path / 'guard.nft'}" in command, command
    rules = (tmp_path / "guard.nft").read_text()
    assert "table inet df12_forward_guard {" in rules, "IPv6 is covered too"
    assert "hook forward priority filter; policy drop;" in rules, rules

    # Removal needs apply; the recording harness of the apply tests covers it.
    host.harness.idempotence(host.variables())

    assert _managed(host), "without apply the guard's files stay"
    assert (tmp_path / "sysctl.d/10-foreign.conf").read_text() == (
        "net.ipv4.ip_forward = 0\n"
    ), "foreign sysctl settings must survive"


def test_the_guard_can_be_declined_for_a_host_that_routes(
    tmp_path: Path,
    make_container_host: cabc.Callable[..., Host],
) -> None:
    """A router keeps forwarding without the drop table."""
    host = make_container_host()

    result = host.harness.converge(
        host.variables(system_ipv4_forwarding=True, system_ipv4_forwarding_guard=False)
    )

    assert result.is_successful(), result
    assert _managed(host) == [
        "libexec/guard.py",
        "units/df12-forward-guard.service",
    ], "no rules may be installed"
    unit = (tmp_path / "units/df12-forward-guard.service").read_text()
    assert "--rules" not in unit, unit


def test_a_foreign_assignment_is_found_behind_a_link(
    tmp_path: Path,
    make_container_host: cabc.Callable[..., Host],
) -> None:
    """Drift is reported even when the file is a link, as 99-sysctl.conf is."""
    host = make_container_host("system_ipv4_forwarding_others")
    (tmp_path / "local.conf").write_text("net/ipv4/ip_forward=0\n", encoding="utf-8")
    (tmp_path / "sysctl.d/99-sysctl.conf").symlink_to(tmp_path / "local.conf")

    result = host.harness.converge(host.variables(system_ipv4_forwarding=True))

    assert result.is_successful(), result
    outcomes = json.dumps(host.harness.read_outcomes())
    assert "10-foreign.conf" in outcomes, outcomes
    assert "99-sysctl.conf" in outcomes, outcomes
