"""Scripted state and observation helpers for the manager refresh tests.

The production `clients` entry point reads the running manager's credentials,
restarts it through the system manager, drains the configured user units, and
asks `guildmaster_info` whether the pool still has holders. The substitutes in
:mod:`buildlimits_manager_refresh_scripts` answer those queries from the state
this module writes, and record every mutating call, so a test can assert
ordering and counts rather than final state alone.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import typing as typ

import yaml

if typ.TYPE_CHECKING:
    import collections.abc as cabc

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
COLLECTION = REPO_ROOT / "ansible/ansible_collections/df12/buildlimits"
ROLE = COLLECTION / "roles/guildmaster"
STATE_FILE_ENV = "BUILDLIMITS_REFRESH_FAKE_STATE"
CALL_LOG_ENV = "BUILDLIMITS_REFRESH_FAKE_CALLS"
GUILD_GID = 990
BUILDER_UID = 4242
CLIENT_UNIT = f"user@{BUILDER_UID}.service"
POOL_TASKS = frozenset({
    "Read the pool before replacing a manager",
    "Wait until nothing holds the token device",
})


@dataclasses.dataclass(slots=True)
class ManagerState:
    """Scripted manager and pool state for one harness run.

    Attributes
    ----------
    manager_pid:
        The running manager's process identifier.
    manager_groups:
        The supplementary groups the manager's process holds.
    restart_groups:
        The supplementary groups a replacement manager holds. A failed
        restart leaves the running manager's groups untouched.
    pool_active:
        Whether the token pool unit is active, so a drain has a holder scan.
    holders:
        Process identifiers the holder scan reports.
    holders_complete:
        Whether the holder scan could read every process.
    vanish_during_drain:
        Whether the manager exits as soon as a unit is stopped, which models a
        manager that dies while the drain runs.
    unreadable_unit_state:
        Whether an is-active query fails with an empty answer instead of
        reporting a state.
    units:
        ``unit -> state`` for the configured drain units.
    stop_fails:
        Whether stopping a drain unit returns a failure.
    restart_fails:
        Whether restarting the manager returns a failure.
    """

    manager_pid: int = 812
    manager_groups: tuple[int, ...] = (4242,)
    active_state: str = "active"
    restart_groups: tuple[int, ...] = (GUILD_GID, 4242)
    pool_active: bool = True
    holders: tuple[int, ...] = ()
    holders_complete: bool = True
    vanish_during_drain: bool = False
    unreadable_unit_state: bool = False
    is_active_answer: str = ""
    start_fails: bool = False
    start_delay: float = 0.0
    show_delay: float = 0.0
    readiness_lag: int = 0
    readiness_calls: int = 0
    restarted: bool = False
    readiness_stall: float = 0.0
    units: dict[str, str] = dataclasses.field(
        default_factory=lambda: {
            "buildlimits-sccache.service": "active",
            "buildlimits-supervisor.service": "active",
        }
    )
    stop_fails: bool = False
    restart_fails: bool = False
    account_exists: bool = True
    group_exists: bool = True
    account_groups: tuple[int, ...] = (GUILD_GID, BUILDER_UID)

    def write(self, path: pathlib.Path) -> None:
        """Write the state document the substitutes read."""
        path.write_text(json.dumps(self.as_document()), encoding="utf-8")

    def as_document(self) -> dict[str, object]:
        """Return the state as the JSON document the substitutes share.

        Returns
        -------
        dict[str, object]
            The scripted state, JSON-ready.
        """
        return {
            "manager_pid": self.manager_pid,
            "manager_groups": list(self.manager_groups),
            "active_state": self.active_state,
            "restart_groups": list(self.restart_groups),
            "pool_active": self.pool_active,
            "holders": list(self.holders),
            "holders_complete": self.holders_complete,
            "vanish_during_drain": self.vanish_during_drain,
            "unreadable_unit_state": self.unreadable_unit_state,
            "is_active_answer": self.is_active_answer,
            "start_fails": self.start_fails,
            "start_delay": self.start_delay,
            "show_delay": self.show_delay,
            "readiness_lag": self.readiness_lag,
            "readiness_calls": self.readiness_calls,
            "restarted": self.restarted,
            "readiness_stall": self.readiness_stall,
            "units": dict(self.units),
            "stop_fails": self.stop_fails,
            "restart_fails": self.restart_fails,
            "account_exists": self.account_exists,
            "group_exists": self.group_exists,
            "account_groups": list(self.account_groups),
        }

    def as_replacement(self) -> ManagerState:
        """Return the state of the manager that replaces this one.

        Returns
        -------
        ManagerState
            A state whose process has a new identifier and the replacement
            groups.
        """
        return ManagerState(
            manager_pid=self.manager_pid + 1,
            manager_groups=self.restart_groups,
            active_state="active",
            restart_groups=self.restart_groups,
            pool_active=self.pool_active,
            holders=self.holders,
            holders_complete=self.holders_complete,
            vanish_during_drain=self.vanish_during_drain,
            unreadable_unit_state=self.unreadable_unit_state,
            is_active_answer=self.is_active_answer,
            start_fails=self.start_fails,
            start_delay=self.start_delay,
            show_delay=self.show_delay,
            readiness_lag=self.readiness_lag,
            readiness_calls=self.readiness_calls,
            restarted=self.restarted,
            readiness_stall=self.readiness_stall,
            units=dict(self.units),
        )


@dataclasses.dataclass(frozen=True, slots=True)
class RefreshFixture:
    """Paths and observation files of one fixture collection."""

    root: pathlib.Path
    collections: pathlib.Path
    bin_dir: pathlib.Path
    log_dir: pathlib.Path
    state: pathlib.Path
    calls: pathlib.Path
    proc_root: pathlib.Path
    linger_root: pathlib.Path
    runtime_root: pathlib.Path
    events: list[dict[str, object]]

    def role_vars(self) -> dict[str, object]:
        """Return the variables the fixture role runs with.

        Returns
        -------
        dict[str, object]
            Role variables naming the fixture roots and one client.
        """
        defaults = role_defaults()
        return {
            "guildmaster_clients": ["builder"],
            "guildmaster_activate": True,
            "guildmaster_client_group": "guild",
            "guildmaster_drain_user_units": [
                {"user": "builder", "unit": "buildlimits-sccache.service"},
                {"user": "builder", "unit": "buildlimits-supervisor.service"},
            ],
            # The fixture role has no defaults of its own, so take the production
            # role defaults; a deadline test pins a short timeout itself.
            "guildmaster_drain_timeout": defaults["guildmaster_drain_timeout"],
            "guildmaster_client_manager_timeout": defaults[
                "guildmaster_client_manager_timeout"
            ],
            "guildmaster_analysis_roots": {
                "proc_root": str(self.proc_root),
                "linger_root": str(self.linger_root),
                "runtime_root": str(self.runtime_root),
            },
        }

    def calls_of(self, command: str) -> list[list[str]]:
        """Return the recorded argument vectors for one command.

        Parameters
        ----------
        command
            The executable name recorded in the call log.

        Returns
        -------
        list[list[str]]
            Argument vectors in call order.
        """
        return [
            typ.cast("list[str]", entry["argv"])
            for entry in self.entries()
            if entry["command"] == command
        ]

    def operations(self) -> list[tuple[str, tuple[str, ...]]]:
        """Return mutating operations in the order the substitutes saw them.

        Returns
        -------
        list[tuple[str, tuple[str, ...]]]
            ``(command, argv)`` pairs for every stop, start or replacement,
            with query calls omitted.
        """
        return [
            (str(entry["command"]), tuple(typ.cast("list[str]", entry["argv"])))
            for entry in self.entries()
            if entry["mutating"]
        ]

    def entries(self) -> list[dict[str, object]]:
        """Read the recorded call log.

        Returns
        -------
        list[dict[str, object]]
            One entry per recorded command.
        """
        if not self.calls.exists():
            return []
        return [
            typ.cast("dict[str, object]", json.loads(line))
            for line in self.calls.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def pool_scans(self) -> int:
        """Return how many holder scans the pool query answered.

        Returns
        -------
        int
            The number of `guildmaster_info` calls.
        """
        return len(self.calls_of("guildmaster_info"))


def role_defaults() -> dict[str, object]:
    """Return the guildmaster role defaults the fixture role does not load.

    Returns
    -------
    dict[str, object]
        The defaults document of the production guildmaster role.

    Raises
    ------
    TypeError
        If the defaults file does not hold a mapping.
    """
    document = yaml.safe_load((ROLE / "defaults/main.yml").read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        message = "guildmaster role defaults must be a mapping"
        raise TypeError(message)
    return typ.cast("dict[str, object]", document)


def create_fixture(root: pathlib.Path) -> RefreshFixture:
    """Create a fixture collection that imports the production client tasks.

    Parameters
    ----------
    root
        An empty temporary directory owned by the test.

    Returns
    -------
    RefreshFixture
        Paths to the fixture collection, its substitutes and observation
        files.
    """
    collections = root / "collections"
    role_tasks = (
        collections / "ansible_collections/df12/buildlimits/roles/clients/tasks"
    )
    role_tasks.mkdir(parents=True)
    collections.joinpath("ansible_collections/df12/buildlimits/galaxy.yml").write_text(
        "namespace: df12\nname: buildlimits\nversion: 1.0.0\n",
        encoding="utf-8",
    )
    # The grant task needs a real account and root, so the fixture imports the
    # mechanism the `clients` entry point includes; the entry point's grant,
    # ordering and gating are pinned by the role contract tests.
    role_tasks.joinpath("main.yml").write_text(
        "---\n"
        "- name: Import the production user-manager refresh tasks\n"
        f'  ansible.builtin.import_tasks: "{ROLE / "tasks/client_managers.yml"}"\n',
        encoding="utf-8",
    )
    role_tasks.joinpath("client_manager_refresh.yml").symlink_to(
        ROLE / "tasks/client_manager_refresh.yml"
    )
    bin_dir = root / "bin"
    bin_dir.mkdir()
    log_dir = root / "logs"
    log_dir.mkdir()
    fixture = RefreshFixture(
        root=root,
        collections=collections,
        bin_dir=bin_dir,
        log_dir=log_dir,
        state=root / "state.json",
        calls=root / "calls.jsonl",
        proc_root=root / "proc",
        linger_root=root / "linger",
        runtime_root=root / "run-user",
        events=[],
    )
    fixture.calls.write_text("", encoding="utf-8")
    fixture.linger_root.mkdir()
    return fixture


def write_manager_proc(
    fixture: RefreshFixture, pid: int, groups: cabc.Iterable[int]
) -> None:
    """Write a manager process status entry.

    Parameters
    ----------
    fixture
        The fixture whose proc tree receives the entry.
    pid
        The manager's process identifier.
    groups
        The supplementary groups the process holds.
    """
    status_dir = fixture.proc_root / str(pid)
    status_dir.mkdir(parents=True, exist_ok=True)
    rendered = " ".join(str(group) for group in groups)
    status_dir.joinpath("status").write_text(
        "Name:\tsystemd\n"
        f"Gid:\t{BUILDER_UID}\t{BUILDER_UID}\t{BUILDER_UID}\t{BUILDER_UID}\n"
        f"Groups:\t{rendered} \n",
        encoding="utf-8",
    )
    runtime = fixture.runtime_root / str(BUILDER_UID) / "systemd"
    runtime.mkdir(parents=True, exist_ok=True)
    runtime.joinpath("private").touch()


def fake_environment(fixture: RefreshFixture) -> dict[str, str]:
    """Return harness environment variables selecting the substitutes.

    Parameters
    ----------
    fixture
        The fixture whose state and call log the substitutes use.

    Returns
    -------
    dict[str, str]
        Environment variables to merge into the harness environment.
    """
    return {
        STATE_FILE_ENV: str(fixture.state),
        CALL_LOG_ENV: str(fixture.calls),
        "PATH": f"{fixture.bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
    }
