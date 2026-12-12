"""Script templates for the user-manager refresh role harness tests.

if typ.TYPE_CHECKING:
    from buildlimits_manager_refresh_fakes import RefreshFixture

The production `clients` tasks run `systemctl`, `journalctl`, `id` and `grep`
and ask `guildmaster_info` whether the pool has holders. These templates answer
those calls from the scripted state a test writes, and record every mutating
call so a test can assert ordering and counts. The production
`user_manager_info` decision is imported unchanged; only its account database
and the pool query are substituted, because an unprivileged test user cannot
supply either.
"""

from __future__ import annotations

import pathlib
import sys
import typing as typ

COLLECTION = (
    pathlib.Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/buildlimits"
)

if typ.TYPE_CHECKING:
    from buildlimits_manager_refresh_fakes import RefreshFixture


def install_substitutes(fixture: RefreshFixture) -> None:
    """Write the fake commands the role's task files invoke.

    Parameters
    ----------
    fixture
        The fixture whose ``bin`` directory receives the executables.
    """
    for tool in ("systemctl", "journalctl", "id", "grep"):
        path = fixture.bin_dir / tool
        path.write_text(
            _SCRIPT.format(python=sys.executable, tool=tool), encoding="utf-8"
        )
        path.chmod(0o755)
    runuser = fixture.bin_dir / "runuser"
    runuser.write_text(_RUNUSER.format(python=sys.executable), encoding="utf-8")
    runuser.chmod(0o755)


def install_collection_plugins(fixture: RefreshFixture) -> None:
    """Give the fixture collection the modules and filters the tasks name.

    The real `user_manager_info` and credential filter are imported from the
    production collection. Two things are replaced, both because an
    unprivileged test user cannot supply them: the account and group lookups
    read a scripted database, and `guildmaster_info` reports a scripted holder
    list rather than scanning every process's descriptors. The decision logic
    itself is the shipped code.

    Parameters
    ----------
    fixture
        The fixture whose collection receives the plugins.
    """
    plugins = fixture.collections / "ansible_collections/df12/buildlimits/plugins"
    (plugins / "modules").mkdir(parents=True)
    (plugins / "module_utils").symlink_to(COLLECTION / "plugins/module_utils")
    (plugins / "filter").symlink_to(COLLECTION / "plugins/filter")
    (plugins / "modules/user_manager_info.py").write_text(
        _ACCOUNT_MODULE, encoding="utf-8"
    )
    (plugins / "modules/guildmaster_info.py").write_text(_POOL_MODULE, encoding="utf-8")


_RUNUSER = '''#!{python}
"""Drop runuser's selector so the harness needs no target account."""

import os
import sys

arguments = sys.argv[1:]
if arguments[:1] == ["-u"]:
    arguments = arguments[2:]
if arguments[:1] == ["--"]:
    arguments = arguments[1:]
if not arguments:
    sys.exit("runuser: missing command")
os.execvp(arguments[0], arguments)
'''

_SCRIPT = '''#!{python}
"""Answer buildlimits user-manager refresh queries from a scripted state."""

import json
import os
import pathlib
import sys
import time

TOOL = {tool!r}
STATE = pathlib.Path(os.environ["BUILDLIMITS_REFRESH_FAKE_STATE"])
CALLS = pathlib.Path(os.environ["BUILDLIMITS_REFRESH_FAKE_CALLS"])
UID = 4242
GUILD_GID = 990
UNIT = "user@4242.service"


def record(argv, mutating):
    entry = {{"command": TOOL, "argv": argv, "mutating": mutating}}
    with CALLS.open("a") as stream:
        stream.write(json.dumps(entry) + "\\n")


def load():
    return json.loads(STATE.read_text())


def save(state):
    STATE.write_text(json.dumps(state))


def main(argv):
    state = load()
    if TOOL == "id":
        record(argv, False)
        print(
            f"uid={{UID}}(builder) gid={{UID}}(builder) "
            f"groups={{UID}}(builder),{{GUILD_GID}}(guild)"
        )
        return 0
    if TOOL == "grep":
        record(argv, False)
        path = pathlib.Path(argv[-1])
        if not path.exists():
            return 2
        for line in path.read_text().splitlines():
            if line.startswith(("Gid:", "Groups:")):
                print(line)
        return 0
    if TOOL == "journalctl":
        record(argv, False)
        print("journal placeholder")
        return 0
    return systemctl(argv, state)


def systemctl(argv, state):
    user_scoped = "--user" in argv
    rest = [arg for arg in argv if not arg.startswith("--machine=")]
    if user_scoped:
        if "is-active" in rest:
            record(argv, False)
            if state.get("unreadable_unit_state"):
                # A failed query prints no state and exits non-zero.
                return 2
            state_name = state.get("is_active_answer") or state["units"].get(
                rest[-1], "inactive"
            )
            print(state_name)
            # The real command exits zero only for an active unit.
            return 0 if state_name == "active" else 3
        if "is-system-running" in rest:
            record(argv, False)
            print("running")
            return 0
        if "stop" in rest:
            record(argv, True)
            if state["stop_fails"]:
                print("unit stop failed", file=sys.stderr)
                return 1
            state["units"][rest[-1]] = "inactive"
            if state.get("vanish_during_drain") and state["manager_pid"]:
                # The manager exits as the drain stops its services.
                state["manager_pid"] = 0
            save(state)
            return 0
        if "start" in rest:
            record(argv, True)
            if state.get("start_delay"):
                time.sleep(state["start_delay"])
            if state.get("start_fails"):
                print("unit start failed", file=sys.stderr)
                return 1
            state["units"][rest[-1]] = "active"
            save(state)
            return 0
        record(argv, False)
        return 0
    if "show" in rest:
        record(argv, False)
        if state.get("show_delay"):
            time.sleep(state["show_delay"])
        if state.get("restarted") and (
            state.get("readiness_calls", 0) < state.get("readiness_lag", 0)
        ):
            state["readiness_calls"] = state.get("readiness_calls", 0) + 1
            save(state)
            if state.get("readiness_stall"):
                time.sleep(state["readiness_stall"])
            print("LoadState=loaded")
            print("UnitFileState=enabled")
            print("ActiveState=activating")
            print("SubState=start")
            print("MainPID=0")
            return 0
        pid = state["manager_pid"] if state["manager_pid"] else 0
        print("LoadState=loaded")
        print("UnitFileState=enabled")
        active_state = state.get("active_state", "active") if pid else "inactive"
        print(f"ActiveState={{active_state}}")
        print("SubState=running")
        print(f"MainPID={{pid}}")
        return 0
    if "restart" in rest or "start" in rest:
        record(argv, True)
        if state["restart_fails"]:
            print("manager start failed", file=sys.stderr)
            return 1
        state["manager_pid"] = state["manager_pid"] + 1
        state["manager_groups"] = state["restart_groups"]
        state["active_state"] = "active"
        state["restarted"] = True
        state["readiness_calls"] = 0
        save(state)
        return 0
    if "status" in rest:
        record(argv, False)
        print("manager status placeholder")
        return 0
    record(argv, False)
    return 0


raise SystemExit(main(sys.argv[1:]))
'''


_POOL_MODULE = '''#!/usr/bin/python
"""Fixture stand-in for guildmaster_info that reports a scripted pool.

The production module scans every process's descriptors to find device
holders, which an unprivileged test user cannot read. This fixture reports the
scripted holder list so the role's drain barrier can be exercised without
root.
"""

import json
import os
import pathlib

from ansible.module_utils.basic import AnsibleModule


def main() -> None:
    """Report the scripted pool state."""
    module = AnsibleModule(argument_spec={}, supports_check_mode=True)
    state = json.loads(
        pathlib.Path(os.environ["BUILDLIMITS_REFRESH_FAKE_STATE"]).read_text()
    )
    log = pathlib.Path(os.environ["BUILDLIMITS_REFRESH_FAKE_CALLS"])
    with log.open("a") as stream:
        stream.write(
            json.dumps({"command": "guildmaster_info", "argv": [], "mutating": False})
        )
        stream.write("\\n")
    active = bool(state["pool_active"])
    module.exit_json(
        changed=False,
        active_state="active" if active else "inactive",
        sub_state="running",
        result="success",
        exec_main_status=0,
        main_pid=900 if active else 0,
        logged_capacity=2 if active else None,
        cuse_available=True,
        device_present=True,
        holders=list(state["holders"]),
        holders_complete=state["holders_complete"],
    )


if __name__ == "__main__":
    main()
'''


_ACCOUNT_MODULE = '''#!/usr/bin/python
"""Fixture entry point that runs the production decision on a scripted database.

The production decision resolves the account and group from the host's name
service. A test cannot create real accounts or groups, so this entry point
supplies a scripted database and then calls the production decision, leaving
every rule to the shipped code.
"""

from __future__ import annotations

import json
import os
import pathlib
import typing as typ

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    user_accounts,
    user_manager,
)


class ScriptedAccounts:
    """Answer account queries from the scripted state document."""

    def __init__(self, database: dict[str, object]) -> None:
        self.database = database

    def account(self, name: str) -> user_accounts.Account:
        """Return the scripted account and its groups."""
        if not self.database["account_exists"]:
            return user_accounts.Account(name=name, uid=None, group_ids=())
        return user_accounts.Account(
            name=name,
            uid=4242,
            group_ids=tuple(
                int(group)
                for group in typ.cast(
                    "list[object]", self.database["account_groups"]
                )
            ),
        )

    def group_id(self, name: str) -> int | None:
        """Return the scripted group identifier."""
        return 990 if self.database["group_exists"] else None


def main() -> None:
    """Run the production decision against the scripted database."""
    module = AnsibleModule(
        argument_spec={
            "user": {"type": "str", "required": True},
            "group": {"type": "str", "required": True},
            "unit": {"type": "str", "default": ""},
            "proc_root": {"type": "path", "default": "/proc"},
            "linger_root": {"type": "path", "default": "/var/lib/systemd/linger"},
            "runtime_root": {"type": "path", "default": "/run/user"},
            "query_timeout": {"type": "int", "default": 0},
            "deadline_epoch": {"type": "float", "default": 0},
        },
        supports_check_mode=True,
    )
    database = json.loads(
        pathlib.Path(os.environ["BUILDLIMITS_REFRESH_FAKE_STATE"]).read_text()
    )
    try:
        result = user_manager.inspect(
            user_manager.ManagerQuery(
                user=str(module.params["user"]),
                group=str(module.params["group"]),
                unit=str(module.params["unit"]),
                proc_root=pathlib.Path(module.params["proc_root"]),
                linger_root=pathlib.Path(module.params["linger_root"]),
                runtime_root=pathlib.Path(module.params["runtime_root"]),
                run_command=module.run_command,
                limits=user_manager.ManagerLimits(
                    query_timeout=int(module.params["query_timeout"]),
                    deadline_epoch=float(module.params["deadline_epoch"]),
                ),
                accounts=lambda: ScriptedAccounts(database),
            )
        )
    except user_manager.QueryError as error:
        module.fail_json(msg=str(error))
    module.exit_json(**result)


if __name__ == "__main__":
    main()
'''
