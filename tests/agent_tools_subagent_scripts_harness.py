"""Run the ``agent_tools`` subagent-script tasks against a temporary home.

The subagent-script tests share this module so that they exercise the role's own
tasks rather than copies of them. ``make_host`` builds a ``ScriptsHost``: a home
directory and the helper checkout that the role reads. ``ScriptsHost.run`` runs
the tasks through ``ansible_runner`` and returns a ``ScriptsRun`` with the
changes, failures and reports. ``run_captured`` runs an installed script, and
``select_tasks`` takes the named tasks from ``conftest.AGENT_TOOLS_TASKS``,
refusing a name that is missing or repeated.

``test_agent_tools_subagent_scripts.py``,
``test_agent_tools_subagent_scripts_check_mode.py`` and
``test_agent_tools_subagent_scripts_names.py`` run the role through it, and
``test_agent_tools_subagent_scripts_harness.py`` tests ``select_tasks``.
"""

from __future__ import annotations

import collections
import dataclasses as dc
import getpass
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed test argv, no shell.
import typing as typ

import yaml
from ansible_runner import interface
from conftest import AGENT_TOOLS_TASKS
from test_yaml_task_utils import load_yaml_tasks

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

HELPERS: typ.Final = frozenset({
    "get-pr",
    "get-project",
    "markdownlint",
    "mdformat-all",
    "notdeadyet",
})
TASK_NAMES: typ.Final = frozenset({
    "Check agent-helper-scripts repository",
    "Decide whether the dry run precedes the first clone",
    "Report the deferred subagent manifest",
    "Use an empty subagent manifest until the checkout is cloned",
    "Record whether the helper executables directory is usable",
    "Load agent_tools subagent manifest",
    "Check the manifest's subagent scripts",
    "Check the subagent script paths",
    "Check the subagent script sources stay in the checkout",
    "Report the skipped copies",
    "Check for the helper executables directory",
    "Ensure ~/.local/bin directory exists for helper executables",
    "Install agent-helper-scripts helper executables",
    "Install the manifest's subagent scripts",
    "Remove retired subagent scripts",
})
MANIFEST_SCRIPTS: typ.Final[list[object]] = [
    {"name": "fixture-lib", "kind": "library"},
    {"name": "fixture-script"},
    {"name": "fixture-retired", "state": "absent"},
]
SCRIPT_SOURCES: typ.Final = {
    "fixture-lib": "fixture_message() { echo library-loaded; }\n",
    "fixture-script": (
        "#!/usr/bin/env bash\n"
        '. "$(dirname "${BASH_SOURCE[0]}")/fixture-lib"\n'
        "fixture_message\n"
    ),
}


@dc.dataclass(frozen=True, slots=True)
class ScriptsRun:
    """Outcome of one run of the script tasks."""

    rc: int
    changed: int
    failures: str
    reports: str
    changed_items: frozenset[tuple[str, str]]

    def changed_by(self, task: str) -> set[str]:
        """Return the script names that *task* reported as changed.

        Returns
        -------
        set[str]
            Item names, one per changed loop result.
        """
        return {item for name, item in self.changed_items if name == task}


@dc.dataclass(frozen=True, slots=True)
class ScriptsHost:
    """A temporary home and the helper checkout its role run reads."""

    root: Path

    @property
    def home(self) -> Path:
        """Managed home directory."""
        return self.root / "home"

    @property
    def checkout(self) -> Path:
        """Helper checkout."""
        return self.root / "agent-helper-scripts"

    @property
    def bin_dir(self) -> Path:
        """The owner's ``~/.local/bin``."""
        return self.home / ".local/bin"

    def script_names(self) -> set[str]:
        """Return the installed names other than the role's fixed helpers.

        Returns
        -------
        set[str]
            Names found in the bin directory.
        """
        return {path.name for path in self.bin_dir.iterdir()} - HELPERS

    def mode(self, name: str) -> int:
        """Return the permission bits of an installed script.

        Returns
        -------
        int
            The mode without the file type.
        """
        return stat.S_IMODE((self.bin_dir / name).stat().st_mode)

    def write_manifest(self, scripts: object) -> None:
        """Stage the sources and a manifest declaring *scripts* (None omits it)."""
        sources = self.checkout / "agents/scripts"
        sources.mkdir(parents=True, exist_ok=True)
        for name in HELPERS:
            (self.checkout / name).write_text("#!/bin/sh\n", encoding="utf-8")
        for name, content in SCRIPT_SOURCES.items():
            (sources / name).write_text(content, encoding="utf-8")
        manifest: dict[str, object] = {"agent_tools_subagents": []}
        if scripts is not None:
            manifest["agent_tools_subagent_scripts"] = scripts
        (self.checkout / "agents/subagents.yml").write_text(
            yaml.safe_dump(manifest), encoding="utf-8"
        )

    def run(
        self,
        *,
        check: bool = False,
        clone: bool = True,
        runtime_config: bool = True,
        overrides: cabc.Mapping[str, object] | None = None,
    ) -> ScriptsRun:
        """Run the role's script tasks, in role order, through ansible-runner.

        *overrides* replaces role variables, as a play's variables would.

        Returns
        -------
        ScriptsRun
            Return code, count of changed tasks and failure messages.
        """
        private = self.root / "runner"
        project = private / "project"
        project.mkdir(parents=True, exist_ok=True)
        self.home.mkdir(exist_ok=True)
        play = {
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "tasks": _role_tasks(),
        }
        (project / "play.yml").write_text(yaml.safe_dump([play]), encoding="utf-8")
        runner = interface.run(
            private_data_dir=str(private),
            playbook="play.yml",
            inventory="localhost ansible_connection=local",
            extravars={
                "ansible_env": {"HOME": str(self.home)},
                "agent_tools_user": getpass.getuser(),
                "agent_tools_repos": {"agent_helper": str(self.checkout)},
                "agent_tools_clone_remote_repos": clone,
                "agent_tools_run_runtime_config": runtime_config,
                **_bin_names(),
                **(overrides or {}),
            },
            envvars={
                "ANSIBLE_HOME": str(self.root / ".ansible"),
                "ANSIBLE_LOCAL_TEMP": str(self.root / ".ansible-tmp"),
                "ANSIBLE_NOCOLOR": "1",
                "ANSIBLE_RETRY_FILES_ENABLED": "0",
            },
            cmdline="--check" if check else None,
            quiet=True,
        )
        return _summarize(runner.rc, list(runner.events))


def make_host(root: Path) -> ScriptsHost:
    """Return a host rooted at *root*.

    Returns
    -------
    ScriptsHost
        A host whose home and checkout are not created yet.
    """
    return ScriptsHost(root)


def run_captured(script: Path) -> str:
    """Execute an installed fixture script and return its standard output.

    Returns
    -------
    str
        The script's standard output.
    """
    # ruff: ignore[subprocess-without-shell-equals-true] - the fixture script, no shell.
    completed = subprocess.run(
        [str(script)], check=True, capture_output=True, text=True, timeout=30
    )
    return completed.stdout


def select_tasks(
    tasks: cabc.Iterable[dict[str, object]], names: cabc.Set[str] = TASK_NAMES
) -> list[dict[str, object]]:
    """Take the named tasks, each of which must appear exactly once.

    Parameters
    ----------
    tasks : collections.abc.Iterable[dict[str, object]]
        The tasks of a task file, in order.
    names : collections.abc.Set[str], optional
        The task names to take.

    Returns
    -------
    list[dict[str, object]]
        The named tasks, in file order.

    Raises
    ------
    ValueError
        If a name is missing or appears more than once, so that a renamed task
        cannot leave the tests unnoticed.
    """
    selected = [task for task in tasks if task.get("name") in names]
    found = collections.Counter(task["name"] for task in selected)
    if wrong := sorted(name for name in names if found[name] != 1):
        message = f"tasks not found exactly once: {', '.join(wrong)}"
        raise ValueError(message)
    return selected


def _bin_names() -> dict[str, object]:
    """Return the role's own values for the executables in ``~/.local/bin``.

    Returns
    -------
    dict[str, object]
        The names from ``vars`` and the launcher paths from ``defaults``.
    """
    role = AGENT_TOOLS_TASKS.parents[1]
    names = {
        "defaults/main.yml": (
            "agent_tools_codegraph_launcher_path",
            "agent_tools_playwright_wrapper_path",
        ),
        "vars/main.yml": (
            "agent_tools_helper_executables",
            "agent_tools_reserved_executables",
        ),
    }
    return {
        key: values[key]
        for path, keys in names.items()
        for values in [yaml.safe_load((role / path).read_text(encoding="utf-8"))]
        for key in keys
    }


def _role_tasks() -> list[dict[str, object]]:
    """Take the script tasks from ``main.yml``, with absolute include paths.

    Returns
    -------
    list[dict[str, object]]
        The tasks, in role order.
    """
    tasks = select_tasks(load_yaml_tasks(AGENT_TOOLS_TASKS))
    for index, task in enumerate(tasks):
        included = task.get("ansible.builtin.include_tasks")
        if included is not None:
            path = AGENT_TOOLS_TASKS.parent / str(included)
            tasks[index] = {**task, "ansible.builtin.include_tasks": str(path)}
    return tasks


def _summarize(rc: int, events: list[object]) -> ScriptsRun:
    """Gather the changes, failures and debug reports of a run.

    Returns
    -------
    ScriptsRun
        The summarized run.
    """
    records = [event for event in events if isinstance(event, dict)]
    passed = _event_data(records, "runner_on_ok")
    items = frozenset(
        (data["task"], data["res"]["item"]["name"])
        for data in _event_data(records, "runner_item_on_ok")
        if _changed_entry(data["res"])
    )
    return ScriptsRun(
        rc,
        sum(bool(data["res"].get("changed")) for data in passed),
        _messages(_event_data(records, "runner_on_failed", "runner_item_on_failed")),
        _messages(d for d in passed if d.get("task_action", "").endswith("debug")),
        items,
    )


def _event_data(
    records: list[dict[str, typ.Any]], *kinds: str
) -> list[dict[str, typ.Any]]:
    """Return the data of the runner events of the given kinds.

    Returns
    -------
    list[dict[str, typ.Any]]
        The ``event_data`` of each matching event.
    """
    return [event["event_data"] for event in records if event.get("event") in kinds]


def _changed_entry(result: dict[str, typ.Any]) -> bool:
    """Tell whether a loop result changed a named manifest entry.

    Returns
    -------
    bool
        Whether it changed and its item has a name.
    """
    item = result.get("item")
    return bool(result.get("changed")) and isinstance(item, dict) and "name" in item


def _messages(events: cabc.Iterable[dict[str, typ.Any]]) -> str:
    """Join the ``msg`` fields of some event data, collapsing whitespace.

    Returns
    -------
    str
        The joined messages.
    """
    text = " ".join(str(data["res"].get("msg", "")) for data in events)
    return " ".join(text.split())
