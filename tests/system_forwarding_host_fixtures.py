"""The recording host for the live forwarding path tests.

The role's task files are copied into a disposable role with the three modules
that would change the machine (package, systemd and sysctl) renamed to
recorders in the fixture collection. ``nft`` is a fake script. The systemd
recorder runs the start and stop commands of the unit the role wrote, so the
role's real guard script runs against a file that stands in for ``ip_forward``.
"""

from __future__ import annotations

import dataclasses
import functools
import getpass
import grp
import os
import shutil
import sys
import typing as typ
from pathlib import Path

import pytest
from forward_guard_fakes import EMPTY, GOOD
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    import collections.abc as cabc

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
FIXTURE_FILES = (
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
RECORDERS = {
    "ansible.builtin.package": ("fake_package", ("name", "state")),
    "ansible.builtin.systemd_service": (
        "fake_systemd",
        ("name", "enabled", "state", "daemon_reload"),
    ),
}
RECORDER_MODULE = """#!/usr/bin/python
import os
import shlex
import subprocess

from ansible.module_utils.basic import AnsibleModule


def main():
    module = AnsibleModule(argument_spec={{key: {{"type": "raw"}} for key in {keys!r}}})
    given = {{k: v for k, v in module.params.items() if v is not None}}
    with open({log!r}, "a", encoding="utf-8") as stream:
        stream.write("{name} " + repr(sorted(given.items())) + "\\n")
    # A unit that already failed runs none of its commands when stopped.
    idle = given.get("state") == "stopped" and os.path.exists({down!r})
    if "{name}" == "fake_systemd" and not idle:
        wanted = "ExecStopPost=" if given["state"] == "stopped" else "ExecStartPre="
        if given["state"] != "started":
            with open({unit!r}, encoding="utf-8") as stream:
                for line in stream:
                    if line.startswith(wanted):
                        command = shlex.split(line[len(wanted):])
                        run = subprocess.run(command, capture_output=True, text=True)
                        if run.returncode:
                            module.fail_json(msg=run.stderr)
    module.exit_json(changed=False)


main()
"""
FAKE_NFT = """#!/bin/sh
[ "$1" = -j ] && shift
echo "nft $1 forwarding=$(cat {root}/ip_forward)" >> "{log}"
[ -e "{root}/nft-fails" ] && {{ echo "no netlink" >&2; exit 1; }}
case "$1" in
  -f)
    [ -e "{root}/bad-rules" ] && exit 1
    cp "{root}/loads" "{root}/table" ;;
  list)
    if [ "$2" = tables ]; then
      [ -e "{root}/nft-garbled" ] && {{ echo "?? not a listing"; exit 0; }}
      [ -e "{root}/table" ] && echo "table inet df12_forward_guard"; exit 0; fi
    if [ -e "{root}/table" ]; then cat "{root}/table"; else cat "{root}/empty"; fi ;;
  *) rm -f "{root}/table" ;;
esac
"""


@dataclasses.dataclass(frozen=True, slots=True)
class Host:
    """The recording tree and harness that stand in for one managed host.

    Parameters
    ----------
    harness
        Harness that runs the fixture role.
    root
        Temporary tree that holds the fake commands and the call log.
    """

    harness: RoleHarness
    root: Path

    @property
    def calls(self) -> list[str]:
        """Calls made by the last run, in order.

        Returns
        -------
        list[str]
            One line for each recorder or ``nft`` call.
        """
        return (self.root / "calls.log").read_text(encoding="utf-8").splitlines()

    @property
    def forwarding(self) -> str:
        """Value of the stand-in forwarding control.

        Returns
        -------
        str
            ``"0"`` or ``"1"``, without the newline.
        """
        return (self.root / "ip_forward").read_text(encoding="ascii").strip()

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
            "system_ipv4_forwarding_owner": getpass.getuser(),
            "system_ipv4_forwarding_group": grp.getgrgid(os.getgid()).gr_name,
            "system_ipv4_forwarding_guard_script": str(root / "libexec/guard.py"),
            "system_ipv4_forwarding_python": sys.executable,
            "system_ipv4_forwarding_control": str(root / "ip_forward"),
            "system_ipv4_forwarding_redirect_command": ["true"],
            "system_ipv4_forwarding_sysctl_sources": [str(root / "sysctl.d")],
            "system_ipv4_forwarding_guard_rules": str(root / "guard.nft"),
            "system_ipv4_forwarding_guard_unit_directory": str(root / "units"),
            "system_ipv4_forwarding_nft": str(root / "bin/nft"),
            **switches,
        }

    def converge(self, *, succeeds: bool = True, **switches: object) -> list[str]:
        """Run the role and return the calls it made, in order.

        Parameters
        ----------
        succeeds
            Whether the run must succeed; ``False`` requires it to fail.
        **switches
            Role variables for this run.

        Returns
        -------
        list[str]
            The calls of this run alone.

        Raises
        ------
        AssertionError
            If the run's outcome is not the one required.
        """
        (self.root / "calls.log").write_text("", encoding="utf-8")
        result = self.harness.converge(self.variables(**switches))
        if result.is_successful() is not succeeds:
            raise AssertionError(result)
        return self.calls


def _write_fixture(role: Path, log: Path) -> None:
    """Copy the role's files, pointing the three modules at recorders."""
    modules = role.parents[1] / "plugins/modules"
    modules.mkdir(parents=True)
    for name in FIXTURE_FILES:
        text = (ROLE_DIR / name).read_text(encoding="utf-8")
        for module, (recorder, _) in RECORDERS.items():
            text = text.replace(
                f"{module}:", f"dev_env_rocky_tests.role_harness.{recorder}:"
            )
        (role / name).parent.mkdir(parents=True, exist_ok=True)
        (role / name).write_text(text, encoding="utf-8")
    unit = log.parent / "units/df12-forward-guard.service"
    for recorder, keys in RECORDERS.values():
        (modules / f"{recorder}.py").write_text(
            RECORDER_MODULE.format(
                name=recorder,
                keys=keys,
                log=str(log),
                unit=str(unit),
                down=str(log.parent / "unit-down"),
            ),
            encoding="utf-8",
        )
    shutil.copy(role / "tasks/ipv4_forwarding.yml", role / "tasks/main.yml")


def make_host(tmp_path: Path, *registers: str) -> Host:
    """Create the recording role and fake commands.

    Parameters
    ----------
    tmp_path
        Empty directory to build the host in.
    *registers
        Names of role results that every run must record.

    Returns
    -------
    Host
        The host, not yet converged.
    """
    collections = tmp_path / "ansible_collections"
    log = tmp_path / "calls.log"
    _write_fixture(
        collections / "dev_env_rocky_tests/role_harness/roles/forward_fixture", log
    )
    for directory in ("bin", "sysctl.d", "units"):
        (tmp_path / directory).mkdir()
    (tmp_path / "ip_forward").write_text("0\n", encoding="ascii")
    (tmp_path / "loads").write_text(GOOD, encoding="utf-8")
    (tmp_path / "empty").write_text(EMPTY, encoding="utf-8")
    (tmp_path / "bin/nft").write_text(
        FAKE_NFT.format(log=log, root=tmp_path), encoding="utf-8"
    )
    (tmp_path / "bin/nft").chmod(0o755)
    harness = RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.forward_fixture",
        config=RoleHarnessConfig(
            collections_path=collections,
            repo_root=tmp_path,
            # As ansible/ansible.cfg sets it on every host. Without it an empty
            # expression stays text, and a fault of that kind goes unseen.
            extra_envvars={"ANSIBLE_JINJA2_NATIVE": "True"},
            # A register named here must be set by every run of the host.
            result_registers=registers,
        ),
    )
    return Host(harness=harness, root=tmp_path)


@pytest.fixture
def make_forwarding_host(tmp_path: Path) -> cabc.Callable[..., Host]:
    """Build a recording host in this test's directory.

    Parameters
    ----------
    tmp_path
        The test's temporary directory.

    Returns
    -------
    collections.abc.Callable
        ``make_host`` bound to that directory; pass it the result names that
        every run must record.
    """
    return functools.partial(make_host, tmp_path)


@pytest.fixture
def host(make_forwarding_host: cabc.Callable[..., Host]) -> Host:
    """Stand in for one managed host.

    Parameters
    ----------
    make_forwarding_host
        Factory for the recording host.

    Returns
    -------
    Host
        The host, not yet converged.
    """
    return make_forwarding_host()
