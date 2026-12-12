"""Fail-closed command substitutes for the admission transition suite.

One example owns one managed home, one ``uv`` substitute, one ``systemctl``
substitute, one status delegate and one ``journalctl`` substitute. Every
invocation is logged as a JSON line beside the substitute, so a transition's
observations come from what the production tasks actually invoked rather than
from what the test expected them to invoke.

The substitutes form a layered boundary, not an operating-system sandbox:

- ``systemctl`` accepts only the argument vectors activation, the restart
  handler and verification use, and logs a rejection with a non-zero exit for
  every other vector.
- The ``systemctl`` substitute resolves first on ``PATH``, and the harness
  preflight fails closed if it does not. This, not the synthetic uid, is the
  primary guard: ``ansible.builtin.systemd_service`` derives
  ``XDG_RUNTIME_DIR`` from the runner's effective uid.
- D-Bus and runtime variables are removed, and the synthetic uid's
  ``/run/user`` directory is required absent as an additional check.
- A canary role proves ``ansible.builtin.systemd_service`` resolves the
  substitute before any admission task runs.
- Every expected user-manager operation is counted positively by the oracle.

The managed home can be written by anything the test process runs, so this
boundary protects against accidental escape and unexpected commands. It does
not confine a hostile process.
"""

from __future__ import annotations

import dataclasses
import shlex
import sys
import typing as typ

from admission_transition_fake_scripts import (
    EXECUTABLES,
    JOURNALCTL_SCRIPT,
    STATUS_SCRIPT,
    SYSTEMCTL_SCRIPT,
    UV_SCRIPT,
)
from admission_transition_logs import line_count, read_events

if typ.TYPE_CHECKING:
    import pathlib

_JOURNAL_OUTPUT = "buildlimits-supervisor: could not open /run/guild-fixture\n"


@dataclasses.dataclass(frozen=True, slots=True)
class LogOffsets:
    """Line counts for the four command logs before one transition.

    Parameters
    ----------
    uv
        ``uv`` log line count.
    systemctl
        ``systemctl`` log line count.
    status
        status delegate log line count.
    journal
        ``journalctl`` log line count.
    """

    uv: int
    systemctl: int
    status: int
    journal: int


# Each command's log lives either beside the substitutes or, for the status
# delegate, beside its fault files. One record per command keeps the reader and
# the offset accessor from repeating that layout four times.
@dataclasses.dataclass(frozen=True, slots=True)
class _CommandLog:
    """One substitute log, addressed relative to the example root.

    Parameters
    ----------
    name
        Log file name.
    directory
        Directory holding the log, relative to the example root.
    """

    name: str
    directory: str

    def path(self, root: pathlib.Path) -> pathlib.Path:
        """Return the log path under *root*.

        Parameters
        ----------
        root
            Example root.

        Returns
        -------
        pathlib.Path
            Absolute log path.
        """
        return root / self.directory / self.name


_BIN_LOGS = "fakes/bin"
_FAULT_LOGS = "fakes"
_UV_LOG = _CommandLog("uv.log", _BIN_LOGS)
_SYSTEMCTL_LOG = _CommandLog("systemctl.log", _BIN_LOGS)
_STATUS_LOG = _CommandLog("status.log", _FAULT_LOGS)
_JOURNAL_LOG = _CommandLog("journalctl.log", _BIN_LOGS)

_LOG_BY_SOURCE = {
    "uv": _UV_LOG,
    "systemctl": _SYSTEMCTL_LOG,
    "status": _STATUS_LOG,
    "journal": _JOURNAL_LOG,
}


@dataclasses.dataclass(frozen=True, slots=True)
class FakeCommands:
    """Paths and readers owned by one transition example.

    Parameters
    ----------
    root
        Example root.
    home
        Managed home the role writes.
    bin_dir
        Console-script directory the uv substitute links into.
    uv
        Path to the ``uv`` substitute.
    systemctl
        Path to the ``systemctl`` substitute.
    status_helper
        Immutable status document producer.
    marker
        Pending-restart marker path.
    tools
        Stand-in uv tool directory.
    legacy_environment
        Vendored uv tool environment path.
    legacy_source
        Vendored source directory path.
    """

    root: pathlib.Path
    home: pathlib.Path
    bin_dir: pathlib.Path
    uv: pathlib.Path
    systemctl: pathlib.Path
    status_helper: pathlib.Path
    marker: pathlib.Path
    tools: pathlib.Path
    legacy_environment: pathlib.Path
    legacy_source: pathlib.Path

    def set_transition(
        self,
        *,
        install_fault: str,
        restart_fault: bool,
        verification: str,
    ) -> None:
        """Write the fault and outcome files read by the substitutes.

        Parameters
        ----------
        install_fault
            ``none``, ``before_mutation`` or ``after_receipt``.
        restart_fault
            Whether the next restart fails.
        verification
            ``healthy`` or ``unhealthy``.
        """
        self._fault_file("uv-fault").write_text(install_fault, encoding="utf-8")
        self._fault_file("restart-fault").write_text(
            "true" if restart_fault else "false", encoding="utf-8"
        )
        self._fault_file("status-outcome").write_text(verification, encoding="utf-8")

    def offsets(self) -> LogOffsets:
        """Return the logs' current line counts.

        Returns
        -------
        LogOffsets
            Counts used to slice the next transition's events.
        """
        return LogOffsets(
            uv=self._line_count(_UV_LOG),
            systemctl=self._line_count(_SYSTEMCTL_LOG),
            status=self._line_count(_STATUS_LOG),
            journal=self._line_count(_JOURNAL_LOG),
        )

    def events(self, source: str, offset: int = 0) -> list[dict[str, object]]:
        """Read one substitute log's events after ``offset`` lines.

        Parameters
        ----------
        source
            ``uv``, ``systemctl``, ``status`` or ``journal``.
        offset
            Number of earlier lines to skip.

        Returns
        -------
        list[dict[str, object]]
            Parsed events in invocation order.
        """
        return read_events(_LOG_BY_SOURCE[source].path(self.root), offset)

    def _log(self, name: str) -> pathlib.Path:
        """Return a log beside the substitutes.

        Returns
        -------
        pathlib.Path
            The log path.
        """
        return self.root / "fakes/bin" / name

    def _fault_file(self, name: str) -> pathlib.Path:
        """Return a fault or outcome file under the fixture directory.

        Returns
        -------
        pathlib.Path
            The file path.
        """
        return self.root / "fakes" / name

    def _line_count(self, log: _CommandLog) -> int:
        """Count the complete lines in one command log.

        Returns
        -------
        int
            Line count, zero when the log is absent.
        """
        return line_count(log.path(self.root))


def install_fakes(
    root: pathlib.Path,
    supervisor_pid: pathlib.Path,
    *,
    include_systemctl: bool = True,
) -> FakeCommands:
    """Write the substitutes for one example.

    Parameters
    ----------
    root
        Example root. The managed home and substitutes live beneath it.
    supervisor_pid
        File the supervisor process controller writes its child pid into.
    include_systemctl
        Whether to install the ``systemctl`` substitute. ``False`` supports the
        isolation control, which must fail before any admission converge.

    Returns
    -------
    FakeCommands
        Paths and readers for the example.
    """
    fakes = _fake_paths(root)
    _create_directories(fakes)
    _write_legacy_markers(fakes)
    _write_status_helper(fakes)
    _write_uv_substitute(fakes)
    if include_systemctl:
        _write_systemctl_substitute(fakes, supervisor_pid)
    _write_journal_substitute(fakes)
    fakes.set_transition(
        install_fault="none", restart_fault=False, verification="healthy"
    )
    return fakes


def _fake_paths(root: pathlib.Path) -> FakeCommands:
    """Return the path record for one example, touching nothing.

    Returns
    -------
    FakeCommands
        Paths derived from *root*.
    """
    fakes_dir = root / "fakes"
    bin_dir = fakes_dir / "bin"
    home = root / "home"
    tools = home / ".local/share/uv/tools"
    return FakeCommands(
        root=root,
        home=home,
        bin_dir=home / ".local/bin",
        uv=bin_dir / "uv",
        systemctl=bin_dir / "systemctl",
        status_helper=fakes_dir / "status-helper.py",
        marker=home / ".local/state/buildlimits/restart-pending",
        tools=tools,
        legacy_environment=tools / "build-limits",
        legacy_source=home / ".local/src/build-limits",
    )


def _create_directories(fakes: FakeCommands) -> None:
    """Create the example's writable directories."""
    for directory in (
        fakes.root / "fakes/bin",
        fakes.bin_dir,
        fakes.root / "fakes",
        fakes.marker.parent,
        fakes.legacy_environment,
        fakes.legacy_source,
    ):
        directory.mkdir(parents=True, exist_ok=True)


def _write_legacy_markers(fakes: FakeCommands) -> None:
    """Seed the vendored paths retirement must remove."""
    (fakes.legacy_environment / "pyvenv.cfg").write_text(
        "home = /usr/bin\n", encoding="utf-8"
    )
    (fakes.legacy_source / "Cargo.toml").write_text(
        '[package]\nname = "build-limits"\n', encoding="utf-8"
    )


def _write_status_helper(fakes: FakeCommands) -> None:
    """Write the immutable status-document producer."""
    _write_script(
        fakes.status_helper,
        STATUS_SCRIPT,
        {
            "status_outcome": str(fakes._fault_file("status-outcome")),
            "status_attempts": str(fakes._fault_file("status-attempts")),
            "status_log": str(fakes._fault_file(_STATUS_LOG.name)),
        },
    )


def _write_uv_substitute(fakes: FakeCommands) -> None:
    """Write the ``uv`` substitute and its console-script links."""
    _write_script(
        fakes.uv,
        UV_SCRIPT,
        {
            "uv_log": str(fakes._log(_UV_LOG.name)),
            "uv_fault": str(fakes._fault_file("uv-fault")),
            "marker": str(fakes.marker),
            "tools": str(fakes.tools),
            "status_helper": shlex.quote(str(fakes.status_helper)),
            "python": shlex.quote(sys.executable),
            "executables": list(EXECUTABLES),
        },
    )


def _write_systemctl_substitute(
    fakes: FakeCommands, supervisor_pid: pathlib.Path
) -> None:
    """Write the ``systemctl`` substitute."""
    _write_script(
        fakes.systemctl,
        SYSTEMCTL_SCRIPT,
        {
            "state": str(fakes._fault_file("manager-state.json")),
            "systemctl_log": str(fakes._log(_SYSTEMCTL_LOG.name)),
            "restart_fault": str(fakes._fault_file("restart-fault")),
            "marker": str(fakes.marker),
            "legacy_environment": str(fakes.legacy_environment),
            "legacy_source": str(fakes.legacy_source),
            "supervisor_pid": str(supervisor_pid),
        },
    )


def _write_journal_substitute(fakes: FakeCommands) -> None:
    """Write the ``journalctl`` substitute and its fixed output."""
    _write_script(
        fakes.root / _BIN_LOGS / "journalctl",
        JOURNALCTL_SCRIPT,
        {
            "journal_log": str(fakes._log(_JOURNAL_LOG.name)),
            "journal_output": str(fakes._fault_file("journal-output")),
        },
    )
    fakes._fault_file("journal-output").write_text(_JOURNAL_OUTPUT, encoding="utf-8")


def _write_script(path: pathlib.Path, template: str, config: dict[str, object]) -> None:
    """Write one executable substitute with its configuration embedded."""
    path.write_text(template.replace("__CONFIG__", repr(config)), encoding="utf-8")
    path.chmod(0o755)
