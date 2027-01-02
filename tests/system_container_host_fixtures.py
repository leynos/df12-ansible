"""The stand-in host for the rootless kind and forwarding task tests.

The task files, templates, defaults, variables and argument specification are
copied verbatim into a disposable collection role, and the internal path and
command variables point at a temporary tree. Nothing here loads a module,
changes a sysctl or touches nftables: the apply switches stay off except where
a fake ``modprobe`` stands in for the real one.
"""

from __future__ import annotations

import dataclasses
import functools
import getpass
import grp
import os
import shutil
import typing as typ
from pathlib import Path

import pytest
import yaml
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    import collections.abc as cabc

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
FIXTURE_FILES = (
    "tasks/rootless_kind.yml",
    "tasks/rootless_kind_preflight.yml",
    "tasks/ipv4_forwarding.yml",
    "tasks/ipv4_forwarding_discover.yml",
    "tasks/ipv4_forwarding_guard.yml",
    "tasks/ipv4_forwarding_guard_declined.yml",
    "tasks/ipv4_forwarding_guard_files.yml",
    "tasks/ipv4_forwarding_guard_leftovers.yml",
    "tasks/ipv4_forwarding_guard_remove.yml",
    "tasks/ipv4_forwarding_guard_tables.yml",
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
    """The temporary tree and harness that stand in for one managed host.

    Parameters
    ----------
    harness
        Harness that runs the fixture role.
    root
        Temporary tree that holds every file and fake command.
    """

    harness: RoleHarness
    root: Path

    def variables(self, **switches: object) -> dict[str, object]:
        """Return the path overrides plus the given role switches.

        Parameters
        ----------
        **switches
            Role variables to set; each replaces any override of that name.

        Returns
        -------
        dict[str, object]
            Extra variables for one run of the role.
        """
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
        """Modules the fake modprobe was asked to load.

        Returns
        -------
        list[str]
            Module names in the order asked; empty when none were.
        """
        log = self.root / "bin/modprobe.log"
        return log.read_text().splitlines() if log.exists() else []


def make_host(tmp_path: Path, *registers: str) -> Host:
    """Create the fixture role, fake tools and a foreign sysctl file.

    Parameters
    ----------
    tmp_path
        Empty directory to build the host in.
    *registers
        Names of role results the harness records.

    Returns
    -------
    Host
        The host, not yet converged.
    """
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
            # As ansible/ansible.cfg sets it on every host. Without it an empty
            # expression stays text, and a fault of that kind goes unseen.
            extra_envvars={"ANSIBLE_JINJA2_NATIVE": "True"},
            result_registers=registers,
        ),
    )
    return Host(harness=harness, root=tmp_path)


@pytest.fixture
def make_container_host(tmp_path: Path) -> cabc.Callable[..., Host]:
    """Build a stand-in host in this test's directory.

    Parameters
    ----------
    tmp_path
        The test's temporary directory.

    Returns
    -------
    collections.abc.Callable
        ``make_host`` bound to that directory; pass it the result names to
        record.
    """
    return functools.partial(make_host, tmp_path)
