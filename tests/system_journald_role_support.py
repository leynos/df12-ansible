"""Support fixtures for the system role's journald retention tests.

The production tasks, handler and template run through the repository role
harness. Only the boundaries that leave the test's temporary tree are
substituted: the role's internal drop-in paths are overridden through extra
vars, and a logging ``systemctl`` earlier on ``PATH`` reports a fixed journald
state. The production shelling-out path stays under test.
"""

from __future__ import annotations

import os
import shutil
import typing as typ

from conftest import REPO_ROOT
from role_harness import RoleHarness, RoleHarnessConfig
from role_harness.runner_streams import run_playbook
from system_journald_fake_systemctl import (
    FakeSystemctlConfig,
    write_fake_systemctl,
)

ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
DROPIN_NAME = "60-dev-env-retention.conf"
DROPIN_DIRECTORY_VARIABLE = "system_journald_dropin_directory"
CURRENT_OWNER = str(os.getuid())
CURRENT_GROUP = str(os.getgid())

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from role_harness.runner_streams import StreamSource

    type RunnerEvent = dict[str, object]

    class _RunnerLike(StreamSource, typ.Protocol):
        """Structural subset of an ansible-runner result the harness reads."""

        rc: int
        status: str
        stats: object
        events: cabc.Iterable[object]

    # RoleHarnessConfig types its runner_run field against the harness's
    # private protocol. This structural twin lets the recording wrapper match
    # that boundary without an `Any` cast.
    type RunnerRun = cabc.Callable[..., _RunnerLike]


def recording_runner(
    events: list[RunnerEvent],
) -> RunnerRun:
    """Return a runner wrapper that records events in emission order.

    Parameters
    ----------
    events : list[RunnerEvent]
        The list that receives each event.

    Returns
    -------
    collections.abc.Callable[..., object]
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
            events.append(typ.cast("RunnerEvent", event))
        return True

    def runner_run(**arguments: object) -> _RunnerLike:
        """Capture ordered events while preserving the real runner result.

        Returns
        -------
        _RunnerLike
            The real Ansible Runner result, which satisfies the harness's
            structural protocol.
        """
        arguments["event_handler"] = handler
        return run_playbook(**arguments)

    return runner_run


def started_task_names(events: list[RunnerEvent]) -> list[str]:
    """Return the names of tasks the run started, handlers included.

    Parameters
    ----------
    events : list[RunnerEvent]
        Runner events from one run.

    Returns
    -------
    list[str]
        Task names in start order.
    """
    names: list[str] = []
    for event in events:
        if event.get("event") != "playbook_on_task_start":
            continue
        name = _event_data(event).get("task")
        if isinstance(name, str):
            names.append(name)
    return names


def failure_messages(events: list[RunnerEvent]) -> list[str]:
    """Return the messages recorded by failed tasks and loop items.

    A failing looped task reports one top-level ``msg`` such as "One or more
    items failed"; each item's own message lives in the nested ``results``
    list. Both shapes are flattened so callers can search for a stable
    diagnostic category.

    Parameters
    ----------
    events : list[RunnerEvent]
        Runner events from one run.

    Returns
    -------
    list[str]
        Failure messages in emission order.
    """
    messages: list[str] = []
    for event in events:
        if event.get("event") != "runner_on_failed":
            continue
        result = _event_data(event).get("res")
        if not isinstance(result, dict):
            continue
        messages.append(str(result.get("msg", "")))
        nested = result.get("results")
        if isinstance(nested, list):
            messages.extend(
                str(item.get("msg", ""))
                for item in nested
                if isinstance(item, dict) and item.get("failed")
            )
    return messages


def _event_data(event: RunnerEvent) -> dict[str, object]:
    """Return an event's ``event_data`` mapping, or an empty one.

    Returns
    -------
    dict[str, object]
        The event's data, empty when it carries none.
    """
    data = event.get("event_data")
    return typ.cast("dict[str, object]", data) if isinstance(data, dict) else {}


class HarnessInputs(typ.NamedTuple):
    """Inputs for one disposable journald role harness."""

    config: FakeSystemctlConfig
    calls_path: Path
    events: list[RunnerEvent]
    interrupt: bool = False
    fail_after: str = "write"


_INTERRUPT_GUARD = (
    "- name: Simulate an interruption ({where})\n"
    "  ansible.builtin.fail:\n"
    "    msg: Simulated interruption\n"
    "  when: system_journald_test_interrupt | default(false) | bool\n"
)
_ANCHORS = {
    "intent": (
        "- name: Persist the journald retention limits\n",
        "before the drop-in write",
    ),
    "write": (
        "- name: Inspect the journald drop-in after the write\n",
        "after the drop-in write",
    ),
}


def _interrupt_journald_tasks(role: Path, fail_after: str) -> None:
    """Insert a test-only failure at a journald task boundary.

    Parameters
    ----------
    role : Path
        Copied role under the disposable collection.
    fail_after : str
        ``"write"`` interrupts between the template and its outcome record;
        ``"intent"`` interrupts before the template runs.

    Raises
    ------
    RuntimeError
        The copied task file no longer contains the expected anchor.
    """
    anchor, where = _ANCHORS[fail_after]
    persist = role / "tasks/journald_persist.yml"
    text = persist.read_text(encoding="utf-8")
    marker_probe_anchor = "- name: Inspect the pending journald activation\n"
    marker_tasks = role / "tasks/journald_marker.yml"
    marker_text = marker_tasks.read_text(encoding="utf-8")
    mutation = (
        "- name: Change the drop-in after the probe (test only)\n"
        "  ansible.builtin.copy:\n"
        '    content: "Stale operator values\\n"\n'
        "    dest: >-\n"
        "      {{ system_journald_dropin_directory }}/"
        "{{ system_journald_dropin_name }}\n"
        "  when: system_journald_test_mutate | default(false) | bool\n"
    )
    if anchor not in text or marker_probe_anchor not in marker_text:
        message = f"journald anchor missing: {anchor!r}"
        raise RuntimeError(message)
    marker_tasks.write_text(
        marker_text.replace(marker_probe_anchor, mutation + marker_probe_anchor, 1),
        encoding="utf-8",
    )
    guard = _INTERRUPT_GUARD.format(where=where)
    persist.write_text(text.replace(anchor, guard + anchor, 1), encoding="utf-8")


def build_harness(tmp_path: Path, inputs: HarnessInputs) -> RoleHarness:
    """Create an isolated role harness for the journald task entry point.

    Parameters
    ----------
    tmp_path : Path
        Disposable root for the copied role, fake commands and runner state.
    inputs : HarnessInputs
        Fake-manager state, call log, event sink and the interruption mode.

    Returns
    -------
    RoleHarness
        Harness importing the production ``journald.yml`` tasks from a
        disposable collection role, with the production handlers available.
    """
    collections = tmp_path / "ansible_collections"
    role = collections / "dev_env_rocky_tests/role_harness/roles/system_fixture"
    role.parent.mkdir(parents=True)
    shutil.copytree(ROLE_DIR, role, ignore=shutil.ignore_patterns("molecule"))
    tasks_from = "journald.yml"
    if inputs.interrupt:
        _interrupt_journald_tasks(role, inputs.fail_after)
    fake_bin = tmp_path / "fake-bin"
    write_fake_systemctl(fake_bin, inputs.calls_path, inputs.config)
    executable_path = os.pathsep.join((str(fake_bin), os.environ.get("PATH", "")))
    return RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.system_fixture",
        config=RoleHarnessConfig(
            collections_path=collections,
            repo_root=tmp_path,
            tasks_from=tasks_from,
            extra_envvars={"PATH": executable_path},
            runner_run=recording_runner(inputs.events),
        ),
    )


class Case(typ.NamedTuple):
    """One isolated role run and its observation files."""

    harness: RoleHarness
    directory: Path
    calls: Path
    events: list[dict[str, object]]


def prepare_case(
    tmp_path: Path,
    config: FakeSystemctlConfig | None = None,
    *,
    interrupt: bool = False,
    fail_after: str = "write",
) -> Case:
    """Create a harness and its temporary drop-in directory.

    Parameters
    ----------
    tmp_path : Path
        Disposable root for the copied role, fake commands and runner state.
    config : FakeSystemctlConfig | None, default=None
        State the fake manager reports. The default is an active journald.
    interrupt : bool, default=False
        Insert the test-only mutation and interruption tasks.
    fail_after : str, default="write"
        ``"write"`` fails after the template; ``"intent"`` before it.

    Returns
    -------
    Case
        The harness and its observation paths.
    """
    directory = tmp_path / "journald.conf.d"
    calls = tmp_path / "systemctl.jsonl"
    events: list[dict[str, object]] = []
    harness = build_harness(
        tmp_path,
        HarnessInputs(
            config=FakeSystemctlConfig() if config is None else config,
            calls_path=calls,
            events=events,
            interrupt=interrupt,
            fail_after=fail_after,
        ),
    )
    return Case(harness, directory, calls, events)


def role_variables(directory: Path, **overrides: object) -> dict[str, object]:
    """Return role variables redirected into *directory*.

    Parameters
    ----------
    directory : Path
        Temporary drop-in directory the role must manage.
    **overrides : object
        Values that replace the defaults for this run, such as a size limit or
        the restart flag.

    Returns
    -------
    dict[str, object]
        Role variables accepted by the production role.
    """
    variables: dict[str, object] = {
        DROPIN_DIRECTORY_VARIABLE: str(directory),
        "system_journald_dropin_owner": CURRENT_OWNER,
        "system_journald_dropin_group": CURRENT_GROUP,
    }
    variables.update(overrides)
    return variables


def expected_dropin(
    max_use: str,
    keep_free: str,
    max_file_size: str = "1G",
    max_files: int = 100,
) -> str:
    """Return the exact rendered journald drop-in content.

    Parameters
    ----------
    max_use : str
        Value of ``SystemMaxUse``.
    keep_free : str
        Value of ``SystemKeepFree``.
    max_file_size : str, default="1G"
        Value of ``SystemMaxFileSize``.
    max_files : int, default=100
        Value of ``SystemMaxFiles``.

    Returns
    -------
    str
        The template's rendered content.
    """
    return (
        "\n".join((
            (
                "# Managed by the dev-env-rocky system role; change the role "
                "variables instead."
            ),
            "[Journal]",
            f"SystemMaxUse={max_use}",
            f"SystemKeepFree={keep_free}",
            f"SystemMaxFileSize={max_file_size}",
            f"SystemMaxFiles={max_files}",
        ))
        + "\n"
    )
