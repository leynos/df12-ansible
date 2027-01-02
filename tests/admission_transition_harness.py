"""Run the production admission tasks for one transition example.

Each example owns a fresh root, a fresh managed home, fresh command
substitutes and a fresh descriptor-limited supervisor process. The disposable
collection role includes the production ``install.yml``, ``units.yml`` and
``activate.yml`` by absolute path; the production handlers and templates are
linked into the role, so a run exercises the same tasks a managed host does.

A mutant case is the only mode that copies production files. The copy is
anchored: the transform must change the file, and a missing anchor fails before
any converge, so production drift cannot make a negative control pass
vacuously.

The isolation boundary is documented in
:mod:`tests.admission_transition_fakes`. It is a fail-closed test harness, not
an operating-system sandbox.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import pathlib
import shutil
import tempfile
import typing as typ

import pytest
import yaml
from admission_package_install import ADMISSION_ROLE, role_defaults
from admission_transition_fakes import FakeCommands, install_fakes
from admission_transition_preflight import preflight
from admission_transition_snapshot import TransitionSnapshot
from admission_transition_state import (
    IsolationPreflightError,
    choose_synthetic_uid,
    ensure_process_gone,
    read_host_state,
)
from admission_verify_role_process import _start_supervisor_process
from ansible_runner import interface
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from admission_transition_model import TransitionInput
    from admission_transition_types import Mutation, RunnerLike

TRANSITION_ROLE = "admission_transitions.contracts.transition"
INSTALL_TASKS = ADMISSION_ROLE / "tasks/install.yml"
UNITS_TASKS = ADMISSION_ROLE / "tasks/units.yml"
ACTIVATE_TASKS = ADMISSION_ROLE / "tasks/activate.yml"
CALLBACK_DIR = pathlib.Path(__file__).resolve().parent / (
    "fixtures/admission_transition_callback"
)
CALLBACK_NAME = "admission_transition_probe"


class _TransitionExample:
    """One fresh lifecycle that runs production admission tasks."""

    def __init__(
        self,
        root: pathlib.Path,
        fakes: FakeCommands,
        synthetic_uid: str,
        mutation: Mutation | None,
    ) -> None:
        """Initialise one lifecycle over the given root and substitutes."""
        self.root = root
        self.fakes = fakes
        self.synthetic_uid = synthetic_uid
        self._mutation = mutation
        self._collections = root / "collections/ansible_collections"
        self._events: list[dict[str, object]] = []
        self._probe_path = root / "config-probe.jsonl"
        self._defaults = role_defaults()
        self._write_roles()
        (root / "async").mkdir(parents=True, exist_ok=True)
        self._harness = RoleHarness(
            root / "runner",
            TRANSITION_ROLE,
            config=RoleHarnessConfig(
                repo_root=root,
                collections_path=self._collections,
                runner_run=self._runner_run,
                extra_envvars={
                    "ANSIBLE_CALLBACK_PLUGINS": str(CALLBACK_DIR),
                    "ANSIBLE_CALLBACKS_ENABLED": CALLBACK_NAME,
                    "ADMISSION_TRANSITION_PROBE": str(self._probe_path),
                    "ADMISSION_TRANSITION_MARKER": str(fakes.marker),
                },
            ),
        )

    def run_transition(self, request: TransitionInput) -> TransitionSnapshot:
        """Run one production transition and capture its observations.

        Parameters
        ----------
        request
            Requested revision, slots, activation and faults.

        Returns
        -------
        TransitionSnapshot
            The run's result, events, logs and final host state.
        """
        self.fakes.set_transition(
            install_fault=request.install_fault,
            restart_fault=request.restart_fault,
            verification=request.verification,
        )
        offsets = self.fakes.offsets()
        start = len(self._events)
        self._probe_path.write_text("", encoding="utf-8")
        result = self._harness.converge(self._variables(request))
        events = tuple(self._events[start:])
        return TransitionSnapshot(
            result=result,
            events=events,
            uv_events=tuple(self.fakes.events("uv", offsets.uv)),
            systemctl_events=tuple(self.fakes.events("systemctl", offsets.systemctl)),
            status_events=tuple(self.fakes.events("status", offsets.status)),
            journal_events=tuple(self.fakes.events("journal", offsets.journal)),
            config_write_marker=self._read_config_probe(),
            host=read_host_state(self.fakes),
        )

    def _read_config_probe(self) -> bool | None:
        """Read the marker state recorded at the last configuration write.

        Returns
        -------
        bool | None
            Recorded marker presence, or ``None`` when no write was recorded.
        """
        if not self._probe_path.exists():
            return None
        records = [
            json.loads(line)
            for line in self._probe_path.read_text(encoding="utf-8").splitlines()
            if line
        ]
        writes = [record for record in records if record.get("config_write")]
        if not writes:
            return None
        return bool(writes[-1].get("marker"))

    def preflight(self) -> None:
        """Prove the fail-closed boundary before any admission converge."""
        preflight(
            root=self.root,
            fakes=self.fakes,
            synthetic_uid=self.synthetic_uid,
            collections_path=self._collections,
        )

    def _runner_run(self, **arguments: object) -> RunnerLike:
        """Capture ordered runner events around the real ansible-runner call.

        Returns
        -------
        RunnerLike
            The real Ansible Runner result.
        """

        def record(event: dict[str, object]) -> bool:
            """Append one deep-copied event and keep the stream open.

            Returns
            -------
            bool
                Always ``True``, so Ansible Runner continues.
            """
            self._events.append(copy.deepcopy(event))
            return True

        arguments["event_handler"] = record
        return typ.cast("RunnerLike", interface.run(**arguments))

    def _variables(self, request: TransitionInput) -> dict[str, object]:
        """Build the production role variables for one transition.

        Returns
        -------
        dict[str, object]
            Variables the production task files read.
        """
        path = f"{self.fakes.bin_dir}:{self.root / 'fakes/bin'}:/usr/bin:/bin"
        return {
            **self._defaults,
            "admission_home": str(self.fakes.home),
            "admission_bin_dir": str(self.fakes.bin_dir),
            "admission_uv": str(self.fakes.uv),
            "admission_package_repository": self._defaults[
                "admission_package_repository"
            ],
            "admission_package_rev": request.revision,
            "admission_python": self._defaults["admission_python"],
            "admission_cache_outcomes": "off",
            "admission_restart_marker": str(self.fakes.marker),
            "admission_activate": request.activate,
            "admission_slots": request.slots,
            "admission_uid": {"stdout": self.synthetic_uid},
            "admission_nofile_limit": 4096,
            "admission_device_group": "",
            "admission_status_retries": 1,
            "admission_status_delay": 0,
            "ansible_env": {"HOME": str(self.fakes.home), "PATH": path},
            "admission_releases_dir": str(
                self.fakes.home / ".local/share/buildlimits-releases"
            ),
            "ansible_async_dir": str(self.root / "async"),
        }

    def _write_roles(self) -> None:
        """Write the disposable transition and canary roles."""
        role = self._collections / "admission_transitions/contracts/roles/transition"
        # The install tasks call this repository's own modules by full name.
        package = self._collections / "df12/buildlimits"
        if not package.is_symlink():
            package.parent.mkdir(parents=True, exist_ok=True)
            package.symlink_to(ADMISSION_ROLE.parents[1])
        if self._mutation is None:
            (role / "tasks").mkdir(parents=True)
            (role / "handlers").symlink_to(ADMISSION_ROLE / "handlers")
            (role / "templates").symlink_to(ADMISSION_ROLE / "templates")
            includes = (INSTALL_TASKS, UNITS_TASKS, ACTIVATE_TASKS)
        else:
            shutil.copytree(ADMISSION_ROLE / "tasks", role / "tasks")
            shutil.copytree(ADMISSION_ROLE / "handlers", role / "handlers")
            (role / "templates").symlink_to(ADMISSION_ROLE / "templates")
            for relative in self._mutation.files:
                self._apply_mutation(role, relative)
            includes = (
                role / "tasks/install.yml",
                role / "tasks/units.yml",
                role / "tasks/activate.yml",
            )
        tasks: list[dict[str, object]] = [
            {
                "name": "Install",
                "ansible.builtin.include_tasks": str(includes[0]),
            },
            {
                "name": "Render units",
                "ansible.builtin.include_tasks": str(includes[1]),
            },
            {
                "name": "Activate",
                "ansible.builtin.include_tasks": str(includes[2]),
                "when": "admission_activate | bool",
            },
        ]
        (role / "tasks/main.yml").write_text(yaml.safe_dump(tasks), encoding="utf-8")
        canary = self._collections / "admission_transitions/contracts/roles/canary"
        (canary / "tasks").mkdir(parents=True)
        (canary / "tasks/main.yml").write_text(
            "---\n"
            "- name: Prove the user-manager command resolves to the substitute\n"
            "  ansible.builtin.systemd_service:\n"
            "    daemon_reload: true\n"
            "    scope: user\n",
            encoding="utf-8",
        )

    def _apply_mutation(self, role: pathlib.Path, relative: str) -> None:
        """Apply one anchored transform to a copied production file.

        Raises
        ------
        IsolationPreflightError
            If the mutation target is outside the copied task and handler
            trees, or the transform leaves the copied file unchanged.
        """
        mutation = self._mutation
        if mutation is None:
            return
        target = pathlib.PurePosixPath(relative)
        if target.as_posix() == "tasks/main.yml":
            message = f"mutation target {relative!r} is the generated wrapper"
            raise IsolationPreflightError(message)
        if not _is_allowed_mutation_target(relative):
            message = f"mutation target {relative!r} is outside tasks/ and handlers/"
            raise IsolationPreflightError(message)
        original = (ADMISSION_ROLE / relative).read_text(encoding="utf-8")
        transformed = mutation.transform(original)
        if transformed == original:
            message = f"mutation left {relative} unchanged"
            raise IsolationPreflightError(message)
        (role / relative).write_text(transformed, encoding="utf-8")


def _is_allowed_mutation_target(relative: str) -> bool:
    """Report whether a mutation target stays in the copied trees.

    Returns
    -------
    bool
        ``True`` for a relative path under ``tasks/`` or ``handlers/``.
    """
    target = pathlib.PurePosixPath(relative)
    if target.is_absolute() or ".." in target.parts:
        return False
    return bool(target.parts) and target.parts[0] in {"tasks", "handlers"}


@contextlib.contextmanager
def transition_example(
    name: str,
    *,
    mutation: Mutation | None = None,
    include_systemctl: bool = True,
) -> cabc.Iterator[_TransitionExample]:
    """Provide one fresh transition lifecycle.

    Parameters
    ----------
    name
        Readable example name used in the temporary directory prefix.
    mutation
        Anchored production-file mutation for a negative control.
    include_systemctl
        Whether to install the ``systemctl`` substitute. ``False`` supports
        the isolation control.

    Yields
    ------
    _TransitionExample
        A lifecycle with a fresh root, fakes and supervisor process.
    """
    # A bounded, short base keeps the supervisor's UNIX socket inside sun_path even
    # when TMPDIR is long.
    with tempfile.TemporaryDirectory(
        prefix=f"admission-{name[:12]}-", dir="/tmp"
    ) as directory:
        root = pathlib.Path(directory)
        uid = choose_synthetic_uid()
        supervisor_directory = root / "supervisor"
        supervisor_directory.mkdir()
        pid: int | None = None
        try:
            with _start_supervisor_process(
                supervisor_directory, nofile_limit=4096
            ) as supervisor:
                pid = supervisor.pid
                fakes = install_fakes(
                    root,
                    supervisor_directory / "supervisor.pid",
                    include_systemctl=include_systemctl,
                )
                with pytest.MonkeyPatch.context() as patch:
                    patch.setenv(
                        "PATH",
                        f"{root / 'fakes/bin'}:{os.environ.get('PATH', '')}",
                    )
                    for variable in (
                        "DBUS_SESSION_BUS_ADDRESS",
                        "DBUS_SYSTEM_BUS_ADDRESS",
                        "XDG_RUNTIME_DIR",
                        "SYSTEMD_OFFLINE",
                    ):
                        patch.delenv(variable, raising=False)
                    example = _TransitionExample(root, fakes, uid, mutation)
                    example.preflight()
                    yield example
        finally:
            if pid is not None:
                ensure_process_gone(pid)
