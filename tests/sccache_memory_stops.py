"""Points at which a run of the sccache memory tasks can be killed.

A test names a task and the run dies right after it, as `kill -9` on
`ansible-playbook` would, so that the following runs are seen to finish the work.
`KILL_RUN` is the script that does the killing and leaves a marker saying it
did. `with_stops` follows every task of a task file with a guarded call of it,
and `task_names` lists the tasks that can be named. `sccache_memory_host` writes
the script and builds its fixture role with these, and
`test_buildlimits_sccache_memory_lifecycle` kills a run after each name in turn;
`test_buildlimits_sccache_memory_kernel` and the main sccache memory tests name
single tasks.
"""

from __future__ import annotations

import sys
import typing as typ

import yaml
from test_buildlimits_unit_contract import ADMISSION

# Kills the whole `ansible-playbook` run that started it, as a lost controller
# or an operator's `kill -9` would: no later task, rescue or handler runs.
KILL_RUN = """\
import os
import signal
from pathlib import Path

pid, found = os.getpid(), None
while pid > 1:
    words = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\\0")[:2]
    if any(word.endswith(b"ansible-playbook") for word in words):
        found = pid
    pid = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
if found is not None:
    Path(__file__).with_name("killed").touch()
    group = os.getpgid(found)
    (os.killpg if group == found else os.kill)(found, signal.SIGKILL)
"""


def task_names() -> list[str]:
    """Name every task of the memory task files, where a run can stop.

    Returns
    -------
    list[str]
        The names, sorted.
    """
    found: list[str] = []
    for source in (ADMISSION / "tasks").glob("sccache_memory*.yml"):
        pending = list(yaml.safe_load(source.read_text(encoding="utf-8")))
        while pending:
            task = pending.pop()
            found.append(task["name"])
            pending += [*task.get("block", []), *task.get("rescue", [])]
    return sorted(found)


def with_stops(tasks: list[dict[str, object]], kill: str) -> list[dict[str, object]]:
    """Follow each task with a point at which the run can be killed.

    Parameters
    ----------
    tasks : list[dict[str, object]]
        A task file's tasks, with their blocks.
    kill : str
        The script that kills the run.

    Returns
    -------
    list[dict[str, object]]
        The tasks, each followed by its stop point.
    """
    stopped: list[dict[str, object]] = []
    for task in tasks:
        for key in ("block", "rescue"):
            if key in task:
                nested = typ.cast("list[dict[str, object]]", task[key])
                task[key] = with_stops(nested, kill)
        stopped += [
            task,
            {
                "name": f"Stop point after: {task['name']}",
                "ansible.builtin.command": {"argv": [sys.executable, kill]},
                "changed_when": False,
                "check_mode": False,
                "when": f"memory_test_kill_after | default('') == {task['name']!r}",
            },
        ]
    return stopped
