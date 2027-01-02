"""Provide the pytest plugin fixture that runs the production verification tasks.

``verification_case`` builds a disposable collection whose role imports
``ansible/ansible_collections/df12/buildlimits/roles/admission/tasks/verify.yml``
and layers deterministic substitutes underneath it: a scripted
``build-limits-status``, a ``systemctl`` backed by a JSON service-state record,
a fixed ``journalctl``, and a ``getent`` that can report the caller's own
supplementary group. Tests set status scenarios and service properties, then
assert on real Ansible events rather than on a reimplementation of the task
list. The fixture also starts a live supervisor stand-in so the credential and
descriptor reads resolve against a real ``/proc`` entry.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import sys
import typing as typ

import pytest
from admission_verify_role_helpers import (
    NOFILE_LIMIT,
    RETRY_COUNT,
    RunnerEvent,
)
from admission_verify_role_process import (
    SupervisorProcess,
    _start_supervisor_process,
    _write_fake_getent,
)
from ansible_runner import interface
from role_harness import RoleHarness, RoleHarnessConfig, RoleResult

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from _pytest.monkeypatch import MonkeyPatch

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
VERIFY_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/buildlimits/roles/admission/tasks/verify.yml"
)


@dataclasses.dataclass(slots=True)
class VerificationCase:
    """Run production verify tasks with deterministic command substitutes."""

    harness: RoleHarness
    events: list[RunnerEvent]
    status_scenarios: pathlib.Path
    status_attempts: pathlib.Path
    service_properties: pathlib.Path
    command_log: pathlib.Path
    stop_after_limits: pathlib.Path
    sentinel: pathlib.Path
    supervisor: SupervisorProcess
    role_variables: dict[str, object]

    def run(
        self,
        statuses: list[dict[str, object]],
        *,
        properties: dict[str, str] | None = None,
        device_group: str = "",
        stop_process_after_limits: bool = False,
    ) -> RoleResult:
        """Run verification with the supplied status and service scenarios.

        Parameters
        ----------
        statuses : list[dict[str, object]]
            Status command outcomes in attempt order; the last outcome repeats.
        properties : dict[str, str] or None
            Service properties overriding the running supervisor defaults.
        device_group : str
            Device group required by the verification tasks.
        stop_process_after_limits : bool
            Stop the supervisor after reading its limits to simulate an exit.

        Returns
        -------
        RoleResult
            The real role harness result, including Ansible task outcomes.
        """
        self.status_scenarios.write_text(json.dumps(statuses), encoding="utf-8")
        self.status_attempts.unlink(missing_ok=True)
        self.command_log.write_text("", encoding="utf-8")
        self.sentinel.unlink(missing_ok=True)
        self.stop_after_limits.unlink(missing_ok=True)
        if stop_process_after_limits:
            self.stop_after_limits.touch()
        self.events.clear()
        state = {
            "LoadState": "loaded",
            "UnitFileState": "enabled",
            "ActiveState": "active",
            "SubState": "running",
            "Result": "success",
            "ExecMainStatus": "0",
            "MainPID": str(self.supervisor.pid),
            "NRestarts": "0",
        }
        if properties is not None:
            state.update(properties)
        self.service_properties.write_text(json.dumps(state), encoding="utf-8")
        variables = self.role_variables | {"admission_device_group": device_group}
        return self.harness.converge(variables)

    @property
    def status_attempt_count(self) -> int:
        """Fake status command invocation count."""
        if not self.status_attempts.exists():
            return 0
        return int(self.status_attempts.read_text(encoding="utf-8"))


@pytest.fixture
def supervisor_process(tmp_path: pathlib.Path) -> cabc.Iterator[SupervisorProcess]:
    """Provide a process with the descriptor limit used by verification.

    Yields
    ------
    SupervisorProcess
        A live, descriptor-limited process for service-state and /proc checks.
    """
    with _start_supervisor_process(tmp_path, nofile_limit=NOFILE_LIMIT) as process:
        yield process


@pytest.fixture
def verification_case(
    tmp_path: pathlib.Path,
    monkeypatch: MonkeyPatch,
    supervisor_process: SupervisorProcess,
) -> VerificationCase:
    """Create an isolated collection importing the production verify file.

    Returns
    -------
    VerificationCase
        The real-Ansible harness and its observation files.
    """
    files = _create_fake_commands(tmp_path, monkeypatch, supervisor_process.socket_path)
    collection_root = _create_test_collection(tmp_path, files.sentinel)
    events: list[RunnerEvent] = []

    def runner_run(**arguments: object) -> object:
        """Capture ordered events while preserving the real runner result.

        Returns
        -------
        object
            The real Ansible Runner result.
        """

        def record_event(event: RunnerEvent) -> bool:
            """Capture ordered Ansible task events.

            Returns
            -------
            bool
                Whether Ansible Runner should continue handling events.
            """
            events.append(event)
            return True

        arguments["event_handler"] = record_event
        return interface.run(**arguments)

    harness = RoleHarness(
        tmp_path / "runner",
        "df12.buildlimits.admission",
        config=RoleHarnessConfig(
            repo_root=collection_root,
            collections_path=collection_root,
            runner_run=typ.cast("typ.Any", runner_run),
        ),
    )
    return VerificationCase(
        harness=harness,
        events=events,
        status_scenarios=files.status_scenarios,
        status_attempts=files.status_attempts,
        service_properties=files.service_properties,
        command_log=files.command_log,
        stop_after_limits=files.stop_after_limits,
        sentinel=files.sentinel,
        supervisor=supervisor_process,
        role_variables={
            "admission_bin_dir": str(files.bin_dir),
            "admission_uid": {"stdout": "4242"},
            "admission_cache_mode": "sccache",
            "admission_cache_outcomes": "off",
            "admission_cache_outcomes_archive_enabled": False,
            "admission_nofile_limit": NOFILE_LIMIT,
            "admission_device": "/run/guild-fixture",
            "admission_status_retries": RETRY_COUNT,
            "admission_status_delay": 0,
        },
    )


@dataclasses.dataclass(frozen=True, slots=True)
class VerificationFiles:
    """Paths and command directory owned by one test invocation."""

    bin_dir: pathlib.Path
    status_scenarios: pathlib.Path
    status_attempts: pathlib.Path
    service_properties: pathlib.Path
    command_log: pathlib.Path
    stop_after_limits: pathlib.Path
    sentinel: pathlib.Path


def _create_test_collection(
    tmp_path: pathlib.Path, sentinel: pathlib.Path
) -> pathlib.Path:
    """Create a temporary collection that imports the production verify file.

    Returns
    -------
    pathlib.Path
        Root of the temporary collection.
    """
    collection_root = tmp_path / "collections"
    tasks_dir = (
        collection_root / "ansible_collections/df12/buildlimits/roles/admission/tasks"
    )
    tasks_dir.mkdir(parents=True)
    collection_root.joinpath(
        "ansible_collections/df12/buildlimits/galaxy.yml"
    ).write_text(
        "namespace: df12\nname: buildlimits\nversion: 1.0.0\n",
        encoding="utf-8",
    )
    # The production verification names the collection's credential filter, so
    # the temporary collection must expose the shipped one rather than a copy.
    plugins = collection_root / "ansible_collections/df12/buildlimits/plugins"
    plugins.mkdir(parents=True)
    (plugins / "module_utils").symlink_to(
        REPO_ROOT / "ansible/ansible_collections/df12/buildlimits/plugins/module_utils"
    )
    (plugins / "modules").symlink_to(
        REPO_ROOT / "ansible/ansible_collections/df12/buildlimits/plugins/modules"
    )
    (plugins / "filter").symlink_to(
        REPO_ROOT / "ansible/ansible_collections/df12/buildlimits/plugins/filter"
    )
    (tasks_dir / "main.yml").write_text(
        "---\n"
        "- name: Import production admission verification\n"
        f'  ansible.builtin.import_tasks: "{VERIFY_TASKS}"\n'
        "- name: Record successful verification continuation\n"
        "  ansible.builtin.command:\n"
        f'    argv: [/usr/bin/touch, "{sentinel}"]\n'
        "  changed_when: false\n",
        encoding="utf-8",
    )
    return collection_root


def _create_fake_commands(
    tmp_path: pathlib.Path, monkeypatch: MonkeyPatch, socket_path: pathlib.Path
) -> VerificationFiles:
    """Install status, service, and journal command substitutes.

    Returns
    -------
    VerificationFiles
        Paths consumed by the fake commands and the role harness.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    files = VerificationFiles(
        bin_dir=bin_dir,
        status_scenarios=tmp_path / "status-scenarios.json",
        status_attempts=tmp_path / "status-attempts",
        service_properties=tmp_path / "service-properties.json",
        command_log=tmp_path / "command-log.jsonl",
        stop_after_limits=tmp_path / "stop-after-limits",
        sentinel=tmp_path / "continued",
    )
    journal_output = tmp_path / "journal-output"
    journal_output.write_text(
        "buildlimits-supervisor: could not open /run/guild-fixture\n",
        encoding="utf-8",
    )
    _write_fake_status_command(
        bin_dir, files.status_scenarios, files.status_attempts, files.command_log
    )
    _write_fake_systemctl(bin_dir, files.service_properties, files.command_log)
    _write_fake_journalctl(bin_dir, journal_output, files.command_log)
    _write_fake_getent(bin_dir, files.stop_after_limits, socket_path)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    return files


def _write_fake_status_command(
    bin_dir: pathlib.Path,
    scenarios: pathlib.Path,
    attempts: pathlib.Path,
    command_log: pathlib.Path,
) -> None:
    """Install a status command driven by a finite JSON sequence."""
    _write_executable(
        bin_dir / "build-limits-status",
        f"""#!{sys.executable}
import json
import pathlib
import sys
scenarios = json.loads(pathlib.Path({str(scenarios)!r}).read_text())
attempts_path = pathlib.Path({str(attempts)!r})
attempt = int(attempts_path.read_text()) if attempts_path.exists() else 0
attempts_path.write_text(str(attempt + 1))
with pathlib.Path({str(command_log)!r}).open('a') as stream:
    stream.write(
        json.dumps({{'command': 'build-limits-status', 'argv': sys.argv[1:]}})
        + '\\n'
    )
result = scenarios[min(attempt, len(scenarios) - 1)]
sys.stdout.write(result.get('stdout', ''))
sys.stderr.write(result.get('stderr', ''))
raise SystemExit(result.get('rc', 0))
""",
    )


def _write_fake_systemctl(
    bin_dir: pathlib.Path, service_properties: pathlib.Path, command_log: pathlib.Path
) -> None:
    """Install systemctl show output from the selected service-state record."""
    _write_executable(
        bin_dir / "systemctl",
        f"""#!{sys.executable}
import json
import pathlib
import sys
arguments = sys.argv[1:]
with pathlib.Path({str(command_log)!r}).open('a') as stream:
    stream.write(json.dumps({{'command': 'systemctl', 'argv': arguments}}) + '\\n')
properties = json.loads(pathlib.Path({str(service_properties)!r}).read_text())
if 'is-active' in arguments:
    sys.stdout.write(properties.get('ActiveState', 'active') + '\\n')
    raise SystemExit(0)
if 'is-enabled' in arguments:
    sys.stdout.write('enabled\\n')
    raise SystemExit(0)
if any(
    action in arguments
    for action in ('daemon-reload', 'restart', 'start', 'stop', 'enable')
):
    raise SystemExit(0)
try:
    property_index = next(
        i for i, arg in enumerate(arguments) if arg.startswith('--property=')
    )
    requested = arguments[property_index].partition('=')[2].split(',')
except StopIteration:
    if '--property' in arguments:
        property_index = arguments.index('--property')
        requested = arguments[property_index + 1].split(',')
    else:
        requested = list(properties)
if '--value' in arguments:
    output = '\\n'.join(properties[name] for name in requested)
else:
    output = '\\n'.join(f'{{name}}={{properties[name]}}' for name in requested)
sys.stdout.write(output)
""",
    )


def _write_fake_journalctl(
    bin_dir: pathlib.Path, journal_output: pathlib.Path, command_log: pathlib.Path
) -> None:
    """Install a fixed journal tail and preserve the diagnostic argv."""
    _write_executable(
        bin_dir / "journalctl",
        f"""#!{sys.executable}
import json
import pathlib
import sys
with pathlib.Path({str(command_log)!r}).open('a') as stream:
    stream.write(json.dumps({{'command': 'journalctl', 'argv': sys.argv[1:]}}) + '\\n')
sys.stdout.write(pathlib.Path({str(journal_output)!r}).read_text())
""",
    )


def _write_executable(path: pathlib.Path, contents: str) -> None:
    """Write an executable fixture command."""
    path.write_text(contents, encoding="utf-8")
    path.chmod(0o755)
