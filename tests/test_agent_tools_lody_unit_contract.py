"""Pin the rendered ``lody-daemon.service`` to Lody's own supervisor.

Lody 0.118 and later restart a worker whose WebAssembly live heap stays over
its budget, but only when a supervisor started it (LodyAI/Lody#3570 and #3571).
An unsupervised ``lody start`` stays up and fails every append, which is what
the reference host did on 2 December. These tests keep the unit on
``lody daemon-runner``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks, task_module_str

REPO_ROOT = Path(__file__).resolve().parents[1]
LODY_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/lody_daemon.yml"
)
NORMAL_STOP_BUDGET_SECONDS = 30 + 5  # the runner's drain grace plus kill wait


def _unit() -> dict[str, str]:
    """Parse the ``[Service]`` options of the unit the install task writes.

    Returns
    -------
    dict[str, str]
        Option values keyed by name; a repeated option keeps its last value.
    """
    task = find_yaml_task(
        load_yaml_tasks(LODY_TASKS), "Install Lody daemon systemd user service"
    )
    content = task_module_str(task, "ansible.builtin.copy", "content")
    service = content.split("[Service]", 1)[1].split("[Install]", 1)[0]
    return dict(
        line.split("=", 1) for line in service.splitlines() if "=" in line.strip()
    )


def test_unit_executes_the_daemon_runner() -> None:
    """Run the supervisor, never the bare worker, as the unit's main process."""
    service = _unit()
    assert service["ExecStart"] == "%h/.bun/bin/lody daemon-runner", (
        "an unsupervised `lody start` never drains and restarts on Loro heap exhaustion"
    )
    assert service["Type"] == "simple", "the runner stays in the foreground"


def test_unit_keeps_its_restart_and_logging_policy() -> None:
    """Retain the failure restart, the journal routing and the tool PATH."""
    service = _unit()
    assert service["Restart"] == "on-failure", (
        "a deliberate `lody daemon stop` exits zero and must stay stopped"
    )
    assert service["RestartSec"] == "5", "the retry cadence is unchanged"
    assert service["StandardOutput"] == "journal", "stdout still reaches the journal"
    assert service["StandardError"] == "journal", "stderr still reaches the journal"
    assert "%h/.local/bin" in service["Environment"], "the tool PATH is kept"


def test_stop_timeout_covers_a_runner_drain() -> None:
    """Leave the runner its whole drain and kill window before systemd kills."""
    timeout = int(re.sub(r"s$", "", _unit()["TimeoutStopSec"]))
    assert timeout > NORMAL_STOP_BUDGET_SECONDS, (
        "systemd must not SIGKILL the group while the runner is still draining"
    )


@pytest.mark.parametrize("forbidden", ["lody start", "KillMode"])
def test_unit_does_not_launch_the_worker_directly(forbidden: str) -> None:
    """Keep the worker a child of the runner and the stop mode at its default."""
    text = "\n".join(f"{key}={value}" for key, value in _unit().items())
    assert forbidden not in text, f"the unit must not set or run {forbidden!r}"
