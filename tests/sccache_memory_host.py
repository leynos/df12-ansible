"""A controlled owner home, control group tree and user manager.

The `systemctl` double models the part of systemd that the memory bound relies
on. A `daemon-reload` reads the unit's drop-ins into the properties that `show`
reports. Since systemd 258 it also writes them to the running unit's control
group; systemd 257 does not. `set-property --runtime` writes both on either,
and leaves one drop-in per property under the runtime directory.

`Host` is what the `test_buildlimits_sccache_memory*` modules use: it builds the
fixture role, with the stops of `sccache_memory_stops` and the `systemctl` of
`sccache_memory_systemctl`, runs it and reads back what it left.
"""

from __future__ import annotations

import configparser
import json
import os
import sys
import typing as typ

import yaml
from buildlimits_manager_refresh_events import record_event
from role_harness import RoleHarness, RoleHarnessConfig
from sccache_memory_stops import KILL_RUN, with_stops
from sccache_memory_systemctl import SYSTEMCTL
from test_buildlimits_unit_contract import ADMISSION

if typ.TYPE_CHECKING:
    from pathlib import Path

COLLECTION = ADMISSION.parents[1]
DROP_IN = "buildlimits-sccache-memory.conf.j2"
UNIT = "buildlimits-sccache.service"
CGROUP = "/user.slice/buildlimits.slice/" + UNIT
GIB = 1024**3
KERNEL_FILES = ("memory.high", "memory.max", "memory.swap.max")
SETTINGS = {
    "admission_sccache_memory_high": "MemoryHigh",
    "admission_sccache_memory_max": "MemoryMax",
    "admission_sccache_memory_swap_max": "MemorySwapMax",
    "admission_sccache_oom_policy": "OOMPolicy",
}


class Host:
    """A controlled owner home, control group tree and user manager."""

    def __init__(
        self,
        tmp_path: Path,
        *,
        anonymous: int | None,
        manager: str = "current",
        systemd: int = 258,
    ) -> None:
        """Lay out the fake host.

        `anonymous` is `None` for a stopped server. `manager` is `current`,
        `silent` (it does not answer), `stuck` (it cannot reload) or a
        `systemctl` verb that does its work and reports failure once. `systemd`
        is the manager's version.
        """
        self.kill = tmp_path / "kill_run.py"
        self.kill.write_text(KILL_RUN, encoding="utf-8")
        collections = _lay_out_collections(tmp_path, str(self.kill))
        self.home = tmp_path / "home"
        units = self.home / ".config/systemd/user"
        units.mkdir(parents=True)
        self.drop_in = units / f"{UNIT}.d/20-memory.conf"
        self.cgroups = tmp_path / "cgroup"
        self.group = self.cgroups / CGROUP.lstrip("/")
        if anonymous is not None:
            self._start_server()
            self.hold(anonymous)
        self.runtime_root = tmp_path / "run"
        self.runtime_dir = self.runtime_root / str(os.getuid())
        self.control = self.runtime_dir / f"systemd/user.control/{UNIT}.d"
        # It always exists where a manager answers.
        self.runtime_dir.mkdir(parents=True)
        self.trace = tmp_path / "trace"
        self.state = tmp_path / "manager.json"
        self.state.write_text(
            json.dumps(
                dict.fromkeys(tuple(SETTINGS.values())[:3], "infinity")
                | {"OOMPolicy": "stop"}
            )
        )
        self.fake = tmp_path / "fake.json"
        self.fake.write_text(
            json.dumps({
                "unit": UNIT,
                "state": str(self.state),
                "group": str(self.group),
                "cgroup": CGROUP,
                "drop_ins": str(self.drop_in.parent),
                "trace": str(self.trace),
                "active": "no" if anonymous is None else "yes",
                "manager": manager,
                "fails_once": manager,
                "systemd": systemd,
            })
        )
        binary = tmp_path / "bin"
        binary.mkdir()
        script = binary / "systemctl"
        script.write_text(f"#!{sys.executable}\n{SYSTEMCTL}", encoding="utf-8")
        script.chmod(0o755)
        runner = tmp_path / "runner"
        runner.mkdir()
        self.events: list[dict[str, object]] = []
        self.harness = RoleHarness(
            runner,
            "fixture.admission.memory",
            config=RoleHarnessConfig(
                collections_path=collections,
                repo_root=tmp_path,
                runner_run=typ.cast("typ.Any", self._run_recording),
                extra_envvars={
                    "PATH": f"{binary}{os.pathsep}{os.environ['PATH']}",
                    "MEMORY_TEST_FAKE": str(self.fake),
                    # As ansible/ansible.cfg has real runs.
                    "ANSIBLE_JINJA2_NATIVE": "True",
                },
            ),
        )

    def _run_recording(self, **arguments: object) -> object:
        """Run Ansible, keeping its events for :meth:`failures`."""  # ruff: ignore[docstring-missing-returns] - Internal helper has a concise local contract.
        from ansible_runner import interface

        arguments["event_handler"] = record_event(self.events)
        return interface.run(**arguments)

    @property
    def killed(self) -> bool:
        """Say whether the last run reached its stop point and was killed."""
        return self.kill.with_name("killed").exists()

    def failures(self) -> str:
        """Return the messages of the tasks that failed, in order.

        Returns
        -------
        str
            One ``msg`` per failed task of every run so far.
        """
        data = (
            typ.cast("dict[str, typ.Any]", event.get("event_data", {}))
            for event in self.events
            if event.get("event") == "runner_on_failed"
        )
        return "\n".join(str(item.get("res", {}).get("msg", "")) for item in data)

    def warnings(self) -> str:
        """Return the warnings of every task so far.

        Returns
        -------
        str
            One line per warning.
        """
        data = (
            typ.cast("dict[str, typ.Any]", event.get("event_data", {}))
            for event in self.events
        )
        return "\n".join(
            str(warning)
            for item in data
            for warning in item.get("res", {}).get("warnings", ())
        )

    def behave(self, manager: str) -> None:
        """Change how the manager behaves from the next call on."""
        fake = json.loads(self.fake.read_text())
        self.fake.write_text(
            json.dumps(fake | {"manager": manager, "fails_once": manager})
        )
        self.state.with_name("failed-once").unlink(missing_ok=True)

    def loads(self, **properties: str) -> None:
        """Have the manager already report *properties*, the kernel untouched."""
        state = json.loads(self.state.read_text())
        self.state.write_text(json.dumps(state | properties))

    def hold(self, anonymous: int, shared: int = 0) -> None:
        """Set the anonymous and shared memory the running server holds."""
        # Page cache is reclaimable, so it must not count against a new limit.
        (self.group / "memory.stat").write_text(
            f"anon {anonymous}\nfile {500 * GIB}\nshmem {shared}\n"
        )

    def _start_server(self) -> None:
        """Create the running server's control group, without limits."""
        self.group.mkdir(parents=True)
        for name in KERNEL_FILES:
            (self.group / name).write_text("max\n")

    def variables(self, **settings: object) -> dict[str, object]:
        """Return the role variables for one run, all settings unset.

        Returns
        -------
        dict[str, object]
            The fake host's paths, an activating run, and *settings*.
        """
        return {
            "admission_home": str(self.home),
            "admission_cgroup_root": str(self.cgroups),
            "admission_runtime_root": str(self.runtime_root),
            "admission_activate": True,
            **dict.fromkeys(SETTINGS),
            **settings,
        }

    def converge(self, **settings: object) -> bool:
        """Run the task file with the given settings, all others unset.

        Returns
        -------
        bool
            Whether the run succeeded.
        """
        self.kill.with_name("killed").unlink(missing_ok=True)
        return self.harness.converge(self.variables(**settings)).is_successful()

    def sections(self) -> dict[str, dict[str, str]]:
        """Parse the drop-in as systemd reads it.

        Returns
        -------
        dict[str, dict[str, str]]
            Each section's directives.
        """
        parser = configparser.ConfigParser(delimiters=("=",), interpolation=None)
        parser.optionxform = str  # ty: ignore[invalid-assignment] - keys keep case.
        parser.read_string(self.drop_in.read_text())
        return {name: dict(parser[name]) for name in parser.sections()}

    def directives(self) -> dict[str, str]:
        """Return the drop-in's settings, all of which are service settings.

        Returns
        -------
        dict[str, str]
            Each directive and its value; empty without a drop-in.

        Raises
        ------
        AssertionError
            If the drop-in has any section but `Service`.
        """
        if not self.drop_in.exists():
            return {}
        sections = self.sections()
        if set(sections) - {"Service"}:
            msg = f"systemd would ignore settings outside [Service]: {sections}"
            raise AssertionError(msg)
        return sections.get("Service", {})

    def manager_limits(self) -> list[str]:
        """Return the limits the manager reports, as the kernel prints them.

        Returns
        -------
        list[str]
            High, max and swap.
        """
        state = json.loads(self.state.read_text())
        return [
            "max" if state[name] == "infinity" else state[name]
            for name in tuple(SETTINGS.values())[:3]
        ]

    def kernel(self) -> list[str]:
        """Return the kernel's high, max and swap limits for the server.

        Returns
        -------
        list[str]
            The three control group files' contents.
        """
        return [(self.group / name).read_text().strip() for name in KERNEL_FILES]

    def runtime_files(self) -> list[str]:
        """Return the drop-ins left in the runtime directory.

        Returns
        -------
        list[str]
            Their file names, sorted.
        """
        return sorted(path.name for path in self.control.glob("*.conf"))

    def calls(self) -> str:
        """Return every `systemctl` call made so far.

        Returns
        -------
        str
            One line per call: the runtime directory, then the arguments.
        """
        return self.trace.read_text() if self.trace.exists() else ""


def _lay_out_collections(tmp_path: Path, kill: str) -> Path:
    """Copy the task files into a fixture role beside the shipped plugins."""  # ruff: ignore[docstring-missing-returns] - Internal helper has a concise local contract.
    collections = tmp_path / "ansible_collections"
    role = collections / "fixture/admission/roles/memory"
    for name in ("tasks", "templates"):
        (role / name).mkdir(parents=True)
    for source in (ADMISSION / "tasks").glob("sccache_memory*.yml"):
        target = "main.yml" if source.stem == "sccache_memory" else source.name
        tasks = yaml.safe_load(source.read_text(encoding="utf-8"))
        (role / "tasks" / target).write_text(
            yaml.safe_dump(with_stops(tasks, kill), sort_keys=False),
            encoding="utf-8",
        )
    (role / "templates" / DROP_IN).write_bytes(
        (ADMISSION / "templates" / DROP_IN).read_bytes()
    )
    shipped = collections / "df12/buildlimits"
    shipped.mkdir(parents=True)
    (shipped / "plugins").symlink_to(COLLECTION / "plugins")
    return collections
