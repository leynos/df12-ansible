"""Provide controlled local commands to the existing Ansible role harness."""

from __future__ import annotations

import dataclasses
import functools
import json
import os
import shutil
import sys
import typing as typ
from pathlib import Path

import yaml
from role_harness import RoleHarness, RoleHarnessConfig
from role_harness.runner_streams import run_playbook

REPO_ROOT = Path(__file__).resolve().parents[1]
SUPPORT_ROLE = (
    REPO_ROOT / "ansible/ansible_collections/df12/agent_configs/roles/molecule_support"
)
SCENARIO = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/system/molecule/rocky10/converge.yml"
)
_FAKE_COMMAND = '''"""Simulate only fixture probes and read-only diagnostics."""
import json
import os
import sys
import time
from pathlib import Path

trace = Path(os.environ["READINESS_TEST_TRACE"])
name = Path(sys.argv[0]).name
arguments = sys.argv[1:]
mode = os.environ["READINESS_TEST_MODE"]
previous = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()] if trace.exists() else []
attempt = sum(row["command"] == name and row["arguments"] == arguments for row in previous) + 1
record = {"command": name, "arguments": arguments, "attempt": attempt}
with trace.open("a", encoding="utf-8") as stream:
    stream.write(json.dumps(record) + "\\n")
if name == "hostnamectl":
    if mode == "timeout":
        time.sleep(3)
    if mode == "permanent" or (mode == "recover" and attempt == 1):
        sys.exit(1)
    print("fixture-host")
elif name == "production-marker":
    print("production reached")
else:
    print("bounded diagnostic " + name + "x" * 1000)
    if mode == "diagnostics-fail":
        sys.exit(9)
'''


@dataclasses.dataclass(slots=True)
class HostnameReadinessCase:
    """Observe a real harness run against controlled temporary fixture commands.

    Attributes
    ----------
    harness
        Repository role runner executing the actual shared helper tasks.
    trace
        Local command-order record written by controlled executables.
    events
        Native Ansible task events retained by the runner's supported observer.
    variables
        Per-test command environment and short deterministic timeout overrides.
    """

    harness: RoleHarness
    trace: Path
    events: list[dict[str, object]]
    variables: dict[str, object]

    def commands(self) -> list[dict[str, object]]:
        """Read only the controlled command log.

        Returns
        -------
        list[dict[str, object]]
            Ordered executable names, argument vectors, and attempt numbers.
        """
        if not self.trace.exists():
            return []
        return [
            json.loads(line)
            for line in self.trace.read_text(encoding="utf-8").splitlines()
        ]

    def failure_messages(self) -> list[str]:
        """Read native task failure messages without accessing runner internals.

        Returns
        -------
        list[str]
            Failure messages delivered through the public event observer.
        """
        messages = []
        for event in self.events:
            if event.get("event") == "runner_on_failed":
                data = typ.cast("dict[str, object]", event["event_data"])
                result = typ.cast("dict[str, object]", data["res"])
                messages.append(str(result.get("msg", "")))
        return messages

    def evidence(self, task_name: str) -> dict[str, object]:
        """Read one successful evidence message from the native task observer.

        Parameters
        ----------
        task_name
            Exact shared task name whose debug message is requested.

        Returns
        -------
        dict[str, object]
            Reported probe or diagnostic metadata, or an empty mapping.
        """
        for event in self.events:
            if event.get("event") != "runner_on_ok":
                continue
            data = typ.cast("dict[str, object]", event.get("event_data", {}))
            if str(data.get("task", "")).endswith(task_name):
                result = typ.cast("dict[str, object]", data.get("res", {}))
                return typ.cast("dict[str, object]", result.get("msg", {}))
        return {}


def _retain_event(events: list[dict[str, object]], event: dict[str, object]) -> bool:
    """Observe a native event while preserving the runner's own artifact writes.

    Returns
    -------
    bool
        True, so the existing harness can still consume native event artifacts.
    """
    events.append(event)
    return True


def _fixture_collection(tmp_path: Path, role_failure: bool) -> Path:
    """Copy the actual scenario boundary around the controlled production role.

    Returns
    -------
    pathlib.Path
        Disposable collection root consumed by the existing role harness.
    """
    collections = tmp_path / "ansible_collections"
    roles = collections / "df12/agent_configs/roles"
    shutil.copytree(SUPPORT_ROLE, roles / "molecule_support")
    wrapper = roles / "hostname_fixture/tasks"
    wrapper.mkdir(parents=True)
    play = yaml.safe_load(SCENARIO.read_text(encoding="utf-8"))[0]
    boundary = play["tasks"][0]
    boundary["block"][1]["ansible.builtin.include_role"]["name"] = (
        "df12.agent_configs.controlled_system"
    )
    boundary["environment"] = "{{ readiness_test_environment }}"
    (wrapper / "main.yml").write_text(yaml.safe_dump([boundary]), encoding="utf-8")
    controlled = roles / "controlled_system/tasks"
    controlled.mkdir(parents=True)
    tasks = [
        {
            "name": "Record the controlled real-role boundary",
            "ansible.builtin.command": {"argv": ["production-marker"]},
            "changed_when": False,
        }
    ]
    if role_failure:
        tasks.append({
            "name": "Original controlled system error",
            "ansible.builtin.fail": {"msg": "original-role-error"},
        })
    (controlled / "main.yml").write_text(yaml.safe_dump(tasks), encoding="utf-8")
    return collections


def _fixture_commands(tmp_path: Path) -> Path:
    """Install only temporary service-query and diagnostic executables.

    Returns
    -------
    pathlib.Path
        Executable directory prepended only to the controlled fixture PATH.
    """
    binary = tmp_path / "bin"
    binary.mkdir()
    script = binary / "controlled-command"
    script.write_text(f"#!{sys.executable}\n{_FAKE_COMMAND}", encoding="utf-8")
    script.chmod(0o755)
    for name in (
        "hostnamectl",
        "production-marker",
        "ps",
        "systemctl",
        "stat",
        "journalctl",
        "cat",
    ):
        (binary / name).symlink_to(script)
    return binary


def make_hostname_readiness_case(
    tmp_path: Path, mode: str, *, role_failure: bool = False
) -> HostnameReadinessCase:
    """Build a disposable collection around the real scenario's rescue boundary.

    Parameters
    ----------
    tmp_path
        Private root for collection, command scripts, and runner state.
    mode
        Controlled readiness outcome: immediate, recover, permanent, timeout,
        or diagnostics-fail.
    role_failure
        Fail the controlled production role after its observable marker.

    Returns
    -------
    HostnameReadinessCase
        Existing repository harness plus command and native event observations.
    """
    collections = _fixture_collection(tmp_path, role_failure)
    binary = _fixture_commands(tmp_path)
    trace = tmp_path / "commands.jsonl"
    events: list[dict[str, object]] = []
    observer = functools.partial(
        run_playbook, event_handler=functools.partial(_retain_event, events)
    )
    config = RoleHarnessConfig(
        collections_path=collections, repo_root=tmp_path, runner_run=observer
    )
    harness = RoleHarness(
        tmp_path / "execution", "df12.agent_configs.hostname_fixture", config=config
    )
    variables = {
        "readiness_test_environment": {
            "PATH": str(binary) + os.pathsep + os.environ["PATH"],
            "READINESS_TEST_TRACE": str(trace),
            "READINESS_TEST_MODE": mode,
        },
        "molecule_support_hostname_timeout": 1,
        "molecule_support_hostname_kill_after": 0.1,
        "molecule_support_hostname_retries": 1,
        "molecule_support_hostname_delay": 0,
        "molecule_support_system_bus_diagnostic_timeout": 1,
        "molecule_support_system_bus_diagnostic_kill_after": 0.1,
        "molecule_support_system_bus_diagnostic_bytes": 64,
    }
    return HostnameReadinessCase(harness, trace, events, variables)
