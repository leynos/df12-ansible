"""Support for the journald flush recovery role tests.

The production tasks and templates run through the repository role harness.
The role's internal locations (script, unit directory, owner and group) are
redirected into a temporary tree through extra vars, and a stateful fake
``systemctl`` earlier on ``PATH`` records every call and remembers which units
are enabled and active. That is what lets these tests see the role's decisions
about reloading, enabling and restarting without a service manager. Molecule
runs the same tasks against a real one.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import textwrap
import typing as typ

from conftest import REPO_ROOT
from role_harness import RoleHarness, RoleHarnessConfig
from system_journald_role_support import recording_runner

if typ.TYPE_CHECKING:
    from pathlib import Path

ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
UNIT = "df12-journald-flush-recovery"
TIMER = f"{UNIT}.timer"
SERVICE = f"{UNIT}.service"

_FAKE = textwrap.dedent(
    '''\
    #!/usr/bin/env python3
    """Record systemctl calls and remember which units are enabled and active."""

    import json
    import pathlib
    import sys

    LOG = pathlib.Path({log!r})
    STATE = pathlib.Path({state!r})
    ARGS = sys.argv[1:]
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(ARGS) + "\\n")
    units = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {{}}
    verb = ARGS[0] if ARGS else ""
    unit = ARGS[-1] if len(ARGS) > 1 else ""
    known = unit in units
    entry = units.get(unit, {{"enabled": False, "active": False}})
    if verb == "is-enabled":
        if not known:
            # The real tool reports a unit with no file as not-found, status 4.
            print("Failed to get unit file state: no such unit", file=sys.stderr)
            raise SystemExit(4)
        print("enabled" if entry["enabled"] else "disabled")
        raise SystemExit(0 if entry["enabled"] else 1)
    if verb == "is-active":
        print("active" if entry["active"] else "inactive")
        raise SystemExit(0 if entry["active"] else 3)
    if verb in ("enable", "disable"):
        on = verb == "enable"
        entry = {{"enabled": on, "active": on if "--now" in ARGS else entry["active"]}}
    elif verb == "restart":
        entry = {{"enabled": entry["enabled"], "active": True}}
    elif verb != "daemon-reload":
        print("fake systemctl: unexpected call", ARGS, file=sys.stderr)
        raise SystemExit(2)
    if verb != "daemon-reload":
        units[unit] = entry
        STATE.write_text(json.dumps(units), encoding="utf-8")
    '''
)


class Case(typ.NamedTuple):
    """One isolated role run and where to look afterwards.

    Attributes
    ----------
    harness : RoleHarness
        Runs the production tasks.
    root : Path
        The directory standing in for ``/`` on the host.
    calls : Path
        The file the fake ``systemctl`` appends each call to.
    events : list[dict[str, object]]
        The runner events Ansible emitted, for failure messages.
    """

    harness: RoleHarness
    root: Path
    calls: Path
    events: list[dict[str, object]]


def read_calls(path: Path) -> list[list[str]]:
    """Return the recorded ``systemctl`` argument vectors in call order.

    Parameters
    ----------
    path : Path
        The fake's call log; it may not exist yet.

    Returns
    -------
    list[list[str]]
        The calls in order.
    """
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def mutating(calls: list[list[str]]) -> list[list[str]]:
    """Return the calls that change the service manager's state.

    Parameters
    ----------
    calls : list[list[str]]
        Recorded ``systemctl`` argument vectors.

    Returns
    -------
    list[list[str]]
        The state-changing calls.
    """
    return [c for c in calls if c[0] not in {"is-enabled", "is-active"}]


def prepare_case(tmp_path: Path) -> Case:
    """Create a harness around a disposable copy of the system role.

    Parameters
    ----------
    tmp_path : Path
        Disposable root for the copied role, fake command and runner state.

    Returns
    -------
    Case
        The harness and the paths to inspect.
    """
    collections = tmp_path / "ansible_collections"
    role = collections / "dev_env_rocky_tests/role_harness/roles/system_fixture"
    role.parent.mkdir(parents=True)
    shutil.copytree(ROLE_DIR, role, ignore=shutil.ignore_patterns("molecule"))
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    calls = tmp_path / "systemctl.jsonl"
    fake = fake_bin / "systemctl"
    fake.write_text(
        _FAKE.format(log=str(calls), state=str(fake_bin / "units.json")),
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    events: list[dict[str, object]] = []
    harness = RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.system_fixture",
        config=RoleHarnessConfig(
            collections_path=collections,
            repo_root=tmp_path,
            tasks_from="journald_flush_recovery.yml",
            extra_envvars={
                "PATH": os.pathsep.join((str(fake_bin), os.environ.get("PATH", "")))
            },
            runner_run=recording_runner(events),
        ),
    )
    return Case(harness, tmp_path / "host", calls, events)


def role_variables(root: Path, **overrides: object) -> dict[str, object]:
    """Return role variables that redirect every managed path into *root*.

    Parameters
    ----------
    root : Path
        The directory standing in for ``/``.
    **overrides : object
        Public settings to change for this run.

    Returns
    -------
    dict[str, object]
        Variables accepted by the production tasks.
    """
    variables: dict[str, object] = {
        "system_journald_flush_install_directory": str(root / "libexec" / UNIT),
        "system_journald_flush_unit_directory": str(root / "systemd"),
        "system_journald_flush_owner": str(os.getuid()),
        "system_journald_flush_group": str(os.getgid()),
    }
    variables.update(overrides)
    return variables
