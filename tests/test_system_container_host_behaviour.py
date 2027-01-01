"""Exercise the system role's rootless kind and IPv4 forwarding tasks.

The task files, templates, defaults, variables and argument specification are
copied verbatim into a disposable collection role, and the internal path and
command variables point at a temporary tree. Nothing here loads a module,
changes a sysctl or touches nftables: the apply switches stay off except where
a fake ``modprobe`` stands in for the real one.

Whether a real boot orders the guard before ``sysctl.d`` is an operator check
described in ``docs/users-guide.md``.

Run with::

    make test
"""

from __future__ import annotations

import dataclasses
import getpass
import grp
import json
import os
import shutil
from pathlib import Path

import yaml
from role_harness import RoleHarness, RoleHarnessConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
FIXTURE_FILES = (
    "tasks/rootless_kind.yml",
    "tasks/rootless_kind_preflight.yml",
    "tasks/ipv4_forwarding.yml",
    "tasks/ipv4_forwarding_discover.yml",
    "tasks/ipv4_forwarding_guard.yml",
    "tasks/ipv4_forwarding_guard_declined.yml",
    "tasks/ipv4_forwarding_guard_remove.yml",
    "tasks/ipv4_forwarding_redirects.yml",
    "templates/df12-forward-guard.nft.j2",
    "templates/df12-forward-guard.service.j2",
    "files/forward_guard.py",
    "defaults/main.yml",
    "vars/main.yml",
    "meta/argument_specs.yml",
)
MODULES = ("ip_tables", "ip6_tables", "iptable_nat", "ip6table_nat")
# ip_tables reports as built in; ip6table_nat can be made to be missing.
FAKE_MODINFO = """#!/bin/sh
root=$(dirname "$0")
[ -e "$root/missing-$3" ] && exit 1
[ "$3" = ip_tables ] && { echo "(builtin)"; exit 0; }
echo "/lib/modules/fake/$3.ko"
"""
FAKE_MODPROBE = """#!/bin/sh
root=$(dirname "$0")
echo "$1" >> "$root/modprobe.log"
mkdir -p "$root/../sys-module/$1"
"""


@dataclasses.dataclass(frozen=True, slots=True)
class Host:
    """The temporary tree and harness that stand in for one managed host."""

    harness: RoleHarness
    root: Path

    def variables(self, **switches: object) -> dict[str, object]:
        """Return the path overrides plus the given role switches."""
        root = self.root
        return {
            "system_rootless_kind_modules_file": str(root / "modules-load.conf"),
            "system_rootless_kind_sys_module_directory": str(root / "sys-module"),
            "system_rootless_kind_modinfo": str(root / "bin/modinfo"),
            "system_rootless_kind_modprobe": str(root / "bin/modprobe"),
            "system_rootless_kind_owner": getpass.getuser(),
            "system_rootless_kind_group": grp.getgrgid(os.getgid()).gr_name,
            "system_ipv4_forwarding_owner": getpass.getuser(),
            "system_ipv4_forwarding_group": grp.getgrgid(os.getgid()).gr_name,
            "system_ipv4_forwarding_guard_script": str(root / "libexec/guard.py"),
            "system_ipv4_forwarding_redirect_command": ["true"],
            "system_ipv4_forwarding_sysctl_sources": [str(root / "sysctl.d")],
            "system_ipv4_forwarding_guard_rules": str(root / "guard.nft"),
            "system_ipv4_forwarding_guard_unit_directory": str(root / "units"),
            "system_ipv4_forwarding_apply": False,
            **switches,
        }

    @property
    def loaded(self) -> list[str]:
        """Modules the fake modprobe was asked to load."""
        log = self.root / "bin/modprobe.log"
        return log.read_text().splitlines() if log.exists() else []


def _make_host(tmp_path: Path, *registers: str) -> Host:
    """Create the fixture role, fake tools and a foreign sysctl file."""
    collections = tmp_path / "ansible_collections"
    role = collections / "dev_env_rocky_tests/role_harness/roles/kind_fixture"
    for name in FIXTURE_FILES:
        (role / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROLE_DIR / name, role / name)
    (role / "tasks/main.yml").write_text(
        yaml.safe_dump([
            {
                "ansible.builtin.include_tasks": "rootless_kind_preflight.yml",
                "when": "system_rootless_kind_prerequisites | bool",
            },
            {"ansible.builtin.include_tasks": "rootless_kind.yml"},
            {"ansible.builtin.include_tasks": "ipv4_forwarding.yml"},
        ]),
        encoding="utf-8",
    )
    for directory in ("bin", "sysctl.d", "units", "sys-module"):
        (tmp_path / directory).mkdir()
    for name, script in (("modinfo", FAKE_MODINFO), ("modprobe", FAKE_MODPROBE)):
        (tmp_path / "bin" / name).write_text(script, encoding="utf-8")
        (tmp_path / "bin" / name).chmod(0o755)
    (tmp_path / "sysctl.d/10-foreign.conf").write_text(
        "net.ipv4.ip_forward = 0\n", encoding="utf-8"
    )
    harness = RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.kind_fixture",
        config=RoleHarnessConfig(
            collections_path=collections,
            repo_root=tmp_path,
            result_registers=registers,
        ),
    )
    return Host(harness=harness, root=tmp_path)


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


def test_nothing_is_managed_by_default(tmp_path: Path) -> None:
    """A host that asks for neither feature is left alone."""
    host = _make_host(tmp_path)

    result = host.harness.converge(host.variables())

    assert result.is_successful(), result
    assert result.changed_count == 0, "the defaults must change nothing"
    assert _managed(host) == [], "no managed file may appear"
    assert host.loaded == [], "no module may be loaded"


def test_prerequisites_persist_all_modules_and_load_only_missing(
    tmp_path: Path,
) -> None:
    """Built-in and loaded modules are accepted; a second run changes nothing."""
    host = _make_host(tmp_path)
    (tmp_path / "sys-module/ip6_tables").mkdir()

    host.harness.idempotence(host.variables(system_rootless_kind_prerequisites=True))

    listed = (tmp_path / "modules-load.conf").read_text().splitlines()[1:]
    assert listed == list(MODULES), "every module must load at boot"
    assert host.loaded == ["iptable_nat", "ip6table_nat"], (
        "only absent, loadable modules may be loaded"
    )


def test_a_module_the_kernel_lacks_fails_before_writing(tmp_path: Path) -> None:
    """A missing capability stops the run without half-configuring the host."""
    host = _make_host(tmp_path)
    (tmp_path / "bin/missing-ip6table_nat").touch()

    result = host.harness.converge(
        host.variables(system_rootless_kind_prerequisites=True)
    )

    assert not result.is_successful(), result
    assert _managed(host) == [], "nothing may be written"
    assert host.loaded == [], "nothing may be loaded"


def test_check_mode_loads_and_writes_nothing(tmp_path: Path) -> None:
    """A dry run reports the pending work only."""
    host = _make_host(tmp_path)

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
) -> None:
    """Enabling writes drop-in and guard; disabling removes only those."""
    host = _make_host(tmp_path)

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


def test_the_guard_can_be_declined_for_a_host_that_routes(tmp_path: Path) -> None:
    """A router keeps forwarding without the drop table."""
    host = _make_host(tmp_path)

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


def test_a_foreign_assignment_is_found_behind_a_link(tmp_path: Path) -> None:
    """Drift is reported even when the file is a link, as 99-sysctl.conf is."""
    host = _make_host(tmp_path, "system_ipv4_forwarding_others")
    (tmp_path / "local.conf").write_text("net/ipv4/ip_forward=0\n", encoding="utf-8")
    (tmp_path / "sysctl.d/99-sysctl.conf").symlink_to(tmp_path / "local.conf")

    result = host.harness.converge(host.variables(system_ipv4_forwarding=True))

    assert result.is_successful(), result
    outcomes = json.dumps(host.harness.read_outcomes())
    assert "10-foreign.conf" in outcomes, outcomes
    assert "99-sysctl.conf" in outcomes, outcomes
