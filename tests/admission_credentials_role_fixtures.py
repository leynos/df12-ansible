"""Provide the real-Ansible fixture for the credential preflight tests.

The production `credentials.yml` runs as the owner and refuses a manager whose
process credentials lack the device group. This fixture imports that file into
a disposable collection and answers the manager query from a scripted systemd
substitute, so a test can assert that the refusal comes before any unit is
installed or started.
"""

from __future__ import annotations

import os
import sys
import typing as typ

import pytest
from admission_credentials_role_support import (
    CREDENTIALS_TASKS,
    GUILD_GID,
    REPO_ROOT,
    CredentialCase,
)
from role_harness import RoleHarness, RoleHarnessConfig
from role_harness.runner_streams import run_playbook

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path


def _create_collection(tmp_path: Path) -> tuple[Path, Path]:
    """Create the disposable collection and its continuation sentinel.

    Parameters
    ----------
    tmp_path
        Disposable root owned by the test.

    Returns
    -------
    tuple[Path, Path]
        The collection root and the sentinel the stand-in install writes.
    """
    collections = tmp_path / "collections"
    role_tasks = (
        collections / "ansible_collections/df12/buildlimits/roles/credentials/tasks"
    )
    role_tasks.mkdir(parents=True)
    collections.joinpath("ansible_collections/df12/buildlimits/galaxy.yml").write_text(
        "namespace: df12\nname: buildlimits\nversion: 1.0.0\n"
    )
    sentinel = tmp_path / "unit-install-ran"
    role_tasks.joinpath("main.yml").write_text(
        "---\n"
        "- name: Import the production credential preflight\n"
        f'  ansible.builtin.import_tasks: "{CREDENTIALS_TASKS}"\n'
        "- name: Stand in for the first unit install\n"
        "  ansible.builtin.command:\n"
        f'    argv: [/usr/bin/touch, "{sentinel}"]\n'
        "  changed_when: false\n",
        encoding="utf-8",
    )
    plugins = collections / "ansible_collections/df12/buildlimits/plugins"
    plugins.mkdir(parents=True)
    (plugins / "module_utils").symlink_to(
        REPO_ROOT / "ansible/ansible_collections/df12/buildlimits/plugins/module_utils"
    )
    (plugins / "filter").symlink_to(
        REPO_ROOT / "ansible/ansible_collections/df12/buildlimits/plugins/filter"
    )
    return collections, sentinel


def _recording_runner(
    events: list[dict[str, object]],
) -> cabc.Callable[..., object]:
    """Return a runner wrapper that records events in emission order.

    Parameters
    ----------
    events
        The list that receives each event.

    Returns
    -------
    Callable[..., object]
        A drop-in for ``ansible_runner.interface.run``.
    """

    def handler(event: object) -> bool:
        """Record one event and let the runner carry on.

        Returns
        -------
        bool
            ``True`` so the runner keeps handling events.
        """
        if isinstance(event, dict):
            events.append(typ.cast("dict[str, object]", event))
        return True

    def runner_run(**arguments: object) -> object:
        """Capture ordered events while preserving the real runner result.

        Returns
        -------
        object
            The real Ansible Runner result.
        """
        arguments["event_handler"] = handler
        return run_playbook(**arguments)

    return runner_run


@pytest.fixture
def credential_case(tmp_path: Path) -> CredentialCase:
    """Create a disposable collection importing the production preflight.

    Parameters
    ----------
    tmp_path
        Disposable root owned by the test.

    Returns
    -------
    CredentialCase
        The harness and its observation files.
    """
    collections, sentinel = _create_collection(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    scenario_path = tmp_path / "scenario.json"
    attempts_path = tmp_path / "attempts"
    calls_path = tmp_path / "systemctl-calls.jsonl"
    calls_path.write_text("", encoding="utf-8")
    proc_root = tmp_path / "proc"
    _write_systemctl(bin_dir, scenario_path, attempts_path, calls_path)
    _write_getent(bin_dir, scenario_path)
    events: list[dict[str, object]] = []
    runner_run = _recording_runner(events)

    harness = RoleHarness(
        tmp_path / "runner",
        "df12.buildlimits.credentials",
        config=RoleHarnessConfig(
            repo_root=tmp_path,
            collections_path=collections,
            runner_run=typ.cast("typ.Any", runner_run),
            extra_envvars={
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            },
        ),
    )
    return CredentialCase(
        harness=harness,
        root=tmp_path,
        scenario_path=scenario_path,
        attempts_path=attempts_path,
        calls_path=calls_path,
        proc_root=proc_root,
        sentinel=sentinel,
        events=events,
    )


def _write_systemctl(
    bin_dir: Path,
    scenario_path: Path,
    attempts_path: Path,
    calls_path: Path,
) -> None:
    """Install a systemctl substitute for the manager readiness query."""
    path = bin_dir / "systemctl"
    path.write_text(
        f"""#!{sys.executable}
import json
import pathlib
import sys
import time
scenario = json.loads(pathlib.Path({str(scenario_path)!r}).read_text())
arguments = sys.argv[1:]
with pathlib.Path({str(calls_path)!r}).open("a") as stream:
    stream.write(json.dumps({{"argv": arguments, "mutating": any(
        verb in arguments for verb in ("restart", "start", "stop", "enable", "disable")
    )}}) + "\\n")
if "show" in arguments and "--property=MainPID" in arguments:
    sys.stdout.write(str(scenario["manager_pid"]) + "\\n")
    raise SystemExit(0)
if "is-system-running" in arguments:
    attempts = pathlib.Path({str(attempts_path)!r})
    count = int(attempts.read_text()) if attempts.exists() else 0
    attempts.write_text(str(count + 1))
    # Sleeps in this process, so killing it leaves no child behind.
    time.sleep(scenario["readiness_delay_seconds"])
    sequence = scenario["state_sequence"] or [scenario["manager_state"]]
    answer = sequence[min(count, len(sequence) - 1)]
    sys.stdout.write(answer + "\\n")
    # The real command exits non-zero for every state but `running`; the role
    # must accept `degraded` on its output, not on the exit status.
    raise SystemExit(0 if answer == "running" else 1)
if "status" in arguments:
    sys.stdout.write("manager status placeholder\\n")
    raise SystemExit(0)
raise SystemExit(0)
""",
        encoding="utf-8",
    )
    path.chmod(0o755)


def _write_getent(bin_dir: Path, scenario_path: Path) -> None:
    """Install a getent substitute reporting the scripted group database."""
    path = bin_dir / "getent"
    path.write_text(
        f"""#!{sys.executable}
import json
import pathlib
import sys
scenario = json.loads(pathlib.Path({str(scenario_path)!r}).read_text())
arguments = sys.argv[1:]
if arguments[:1] == ["group"]:
    if not scenario["group_present"]:
        raise SystemExit(2)
    name = arguments[-1]
    if name in (str({GUILD_GID}), "guild"):
        sys.stdout.write(f"guild:x:{GUILD_GID}:\\n")
        raise SystemExit(0)
    raise SystemExit(2)
raise SystemExit(2)
""",
        encoding="utf-8",
    )
    path.chmod(0o755)
