"""Run the system role's live forwarding path against recording stand-ins.

The role's task files are copied into a disposable role with the three modules
that would change the machine (package, systemd and sysctl) renamed to
recorders in the fixture collection. ``nft`` is a fake script. The systemd recorder runs the start and stop
commands of the unit the role wrote, so the role's real guard script runs
against a file that stands in for ``ip_forward``.
"""

from __future__ import annotations

import dataclasses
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

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
FIXTURE_FILES = (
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
    if "{name}" == "fake_systemd":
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
case "$1" in
  -f)
    [ -e "{root}/bad-rules" ] && exit 1
    cp "{root}/loads" "{root}/table" ;;
  list)
    if [ "$2" = tables ]; then
      [ -e "{root}/table" ] && echo "table inet df12_forward_guard"; exit 0; fi
    if [ -e "{root}/table" ]; then cat "{root}/table"; else cat "{root}/empty"; fi ;;
  *) rm -f "{root}/table" ;;
esac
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

    @property
    def forwarding(self) -> str:
        """Value of the stand-in forwarding control."""
        return (self.root / "ip_forward").read_text(encoding="ascii").strip()

    def variables(self, **switches: object) -> dict[str, object]:
        """Return the path overrides plus the given role switches."""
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
        """Run the role and return the calls it made, in order."""
        (self.root / "calls.log").write_text("", encoding="utf-8")
        result = self.harness.converge(self.variables(**switches))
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
    unit = log.parent / "units/df12-forward-guard.service"
    for recorder, keys in RECORDERS.values():
        (modules / f"{recorder}.py").write_text(
            RECORDER_MODULE.format(
                name=recorder,
                keys=keys,
                log=str(log),
                unit=str(unit),
            ),
            encoding="utf-8",
        )
    shutil.copy(role / "tasks/ipv4_forwarding.yml", role / "tasks/main.yml")


def _make_host(tmp_path: Path, *registers: str) -> Host:
    """Create the recording role and fake commands."""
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
            # A register named here must be set by every run of the host.
            result_registers=registers,
        ),
    )
    return Host(harness=harness, root=tmp_path)


@pytest.fixture
def host(tmp_path: Path) -> Host:
    """Stand in for one managed host."""
    return _make_host(tmp_path)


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
    tmp_path: Path, *, changes: bool
) -> None:
    """The role reports what forwarding did to the redirect settings."""
    host = _make_host(tmp_path, "system_ipv4_forwarding_report")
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
