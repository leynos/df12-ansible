"""Run the system role's live forwarding path against recording stand-ins.

The role's task files are copied into a disposable role with the three modules
that would change the machine (package, systemd and sysctl) renamed to
recorders in the fixture collection. ``nft`` and the ``sysctl`` command are fake scripts. Every
condition and the task order are the role's own.
"""

from __future__ import annotations

import dataclasses
import getpass
import grp
import os
import shutil
from pathlib import Path

import pytest
from role_harness import RoleHarness, RoleHarnessConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
FIXTURE_FILES = (
    "tasks/ipv4_forwarding.yml",
    "tasks/ipv4_forwarding_guard.yml",
    "tasks/ipv4_forwarding_guard_remove.yml",
    "templates/df12-forward-guard.nft.j2",
    "templates/df12-forward-guard.service.j2",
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
    "ansible.posix.sysctl": (
        "fake_sysctl",
        ("name", "value", "state", "sysctl_file", "sysctl_set", "reload"),
    ),
}
RECORDER_MODULE = """#!/usr/bin/python
import os

from ansible.module_utils.basic import AnsibleModule


def main():
    module = AnsibleModule(argument_spec={{key: {{"type": "raw"}} for key in {keys!r}}})
    given = {{k: v for k, v in module.params.items() if v is not None}}
    with open({log!r}, "a", encoding="utf-8") as stream:
        stream.write("{name} " + repr(sorted(given.items())) + "\\n")
    if "{name}" == "fake_sysctl":
        with open(given["sysctl_file"], "w", encoding="utf-8") as stream:
            stream.write(given["name"] + "=" + given["value"] + "\\n")
    if "{name}" == "fake_systemd" and os.path.exists({broken!r}):
        module.fail_json(msg="the unit failed to start")
    module.exit_json(changed=False)


main()
"""
FAKE_NFT = """#!/bin/sh
echo "nft $*" >> "{log}"
[ "$1" = list ] && [ ! -e "{root}/table" ] && exit 1
if [ "$1" = -f ]; then
    [ -e "{root}/bad-rules" ] && exit 1
    touch "{root}/table"
fi
exit 0
"""
FAKE_SYSCTL = """#!/bin/sh
echo "sysctl $*" >> "{log}"
"""


@dataclasses.dataclass(frozen=True, slots=True)
class Host:
    """The recording tree and harness that stand in for one managed host."""

    harness: RoleHarness
    root: Path

    @property
    def calls(self) -> list[str]:
        """Calls made by the last run, in order."""
        return (self.root / "calls.log").read_text(encoding="utf-8").splitlines()

    def converge(self, *, succeeds: bool = True, **switches: object) -> list[str]:
        """Run the role and return the calls it made, in order."""
        root = self.root
        (root / "calls.log").write_text("", encoding="utf-8")
        result = self.harness.converge({
            "system_ipv4_forwarding_owner": getpass.getuser(),
            "system_ipv4_forwarding_group": grp.getgrgid(os.getgid()).gr_name,
            "system_ipv4_forwarding_dropin": str(root / "sysctl.d/99-zz.conf"),
            "system_ipv4_forwarding_sysctl_sources": [str(root / "sysctl.d")],
            "system_ipv4_forwarding_guard_rules": str(root / "guard.nft"),
            "system_ipv4_forwarding_guard_unit_directory": str(root / "units"),
            "system_ipv4_forwarding_nft": str(root / "bin/nft"),
            **switches,
        })
        assert result.is_successful() is succeeds, result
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
    for recorder, keys in RECORDERS.values():
        (modules / f"{recorder}.py").write_text(
            RECORDER_MODULE.format(
                name=recorder,
                keys=keys,
                log=str(log),
                broken=str(log.parent / "broken-unit"),
            ),
            encoding="utf-8",
        )
    shutil.copy(role / "tasks/ipv4_forwarding.yml", role / "tasks/main.yml")


@pytest.fixture
def host(tmp_path: Path) -> Host:
    """Create the recording role and fake commands."""
    collections = tmp_path / "ansible_collections"
    log = tmp_path / "calls.log"
    _write_fixture(
        collections / "dev_env_rocky_tests/role_harness/roles/forward_fixture", log
    )
    for directory in ("bin", "sysctl.d", "units"):
        (tmp_path / directory).mkdir()
    for name, script in (("nft", FAKE_NFT), ("sysctl", FAKE_SYSCTL)):
        (tmp_path / "bin" / name).write_text(
            script.format(log=log, root=tmp_path), encoding="utf-8"
        )
        (tmp_path / "bin" / name).chmod(0o755)
    harness = RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.forward_fixture",
        config=RoleHarnessConfig(
            collections_path=collections,
            repo_root=tmp_path,
            extra_envvars={"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"},
        ),
    )
    return Host(harness=harness, root=tmp_path)


def _position(calls: list[str], *fragments: str) -> int:
    """Index of the one call holding every fragment."""
    found = [i for i, call in enumerate(calls) if all(f in call for f in fragments)]
    assert len(found) == 1, f"expected one call with {fragments}: {calls}"
    return found[0]


def test_the_guard_is_running_before_forwarding_is_applied(host: Host) -> None:
    """Install, enable and start the guard, then set the live value."""
    calls = host.converge(system_ipv4_forwarding=True)

    installed = _position(calls, "fake_package", "nftables")
    started = _position(calls, "fake_systemd", "df12-forward-guard", "restarted")
    loaded = _position(calls, f"nft -f {host.root / 'guard.nft'}")
    enabled = _position(calls, "fake_sysctl", "('sysctl_set', True)")
    assert installed < started < loaded < enabled, calls
    assert (host.root / "table").exists(), "the guard table must be loaded"


def test_a_flushed_guard_table_is_loaded_again(host: Host) -> None:
    """The unit stays active after a flush, so the table itself is checked."""
    host.converge(system_ipv4_forwarding=True)
    (host.root / "table").unlink()

    calls = host.converge(system_ipv4_forwarding=True)

    _position(calls, f"nft -f {host.root / 'guard.nft'}")
    assert (host.root / "table").exists(), "the guard table must be back"


def test_forwarding_is_off_before_the_guard_is_removed(host: Host) -> None:
    """Rolling back never leaves the host forwarding without the drop table."""
    host.converge(system_ipv4_forwarding=True)

    calls = host.converge(system_ipv4_forwarding=False)

    off = _position(calls, "sysctl -w net.ipv4.ip_forward=0")
    stopped = _position(calls, "fake_systemd", "stopped")
    assert off < stopped, calls
    assert not (host.root / "guard.nft").exists(), "the rules must be removed"


@pytest.mark.parametrize("fault", ["broken-unit", "bad-rules"])
def test_forwarding_stays_off_when_the_guard_fails(host: Host, fault: str) -> None:
    """A unit that will not start, or rules that will not load, stop the run."""
    (host.root / fault).touch()

    calls = host.converge(succeeds=False, system_ipv4_forwarding=True)

    assert not [call for call in calls if "fake_sysctl" in call], calls
    assert not (host.root / "sysctl.d/99-zz.conf").exists(), "nothing may persist"
