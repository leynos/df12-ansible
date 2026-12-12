"""Git repository and stand-in engine fixtures for launcher tests.

Run the launcher contract suites with::

    uv run pytest tests/test_codegraph_launcher_*.py
"""

from __future__ import annotations

import dataclasses as dc
import os
import pathlib
import pwd
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixture processes use fixed argv.
import sys
import time
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

from agent_tools_fake_systemctl import (
    FakeSystemctlOptions,
)
from agent_tools_fake_systemctl_factory import write_fake_systemctl
from codegraph_launcher_test_installation import TEST_CGROUP_ENV
from codegraph_launcher_test_utils import (
    REPO_ROOT,
    STAND_IN_ENGINE,
    LauncherHarness,
    read_engine_events,
)

LINKED_WORKTREE_GIT_ENTRY_ERROR = "linked worktree must represent .git as a file"
ENGINE_EXITED_BEFORE_BINDING = "stand-in engine exited before binding: "
ENGINE_DID_NOT_RECORD_START = "stand-in engine did not record its start event"
ENGINE_STDERR_FILENAME = "engine-stderr.log"


@dc.dataclass(frozen=True, slots=True)
class LauncherRunOverrides:
    """Systemd and engine-mode values varied by one launcher test.

    Parameters
    ----------
    active_state : str, default="active"
        ActiveState returned by the fake user manager.
    load_state : str, default="loaded"
        LoadState returned by the fake user manager.
    main_pid : str | None, default=None
        MainPID override; None reports the fixture engine process.
    control_group : str | None, default=None
        ControlGroup override; None reports the fixture engine's cgroup, or the
        private test cgroup when the runner exposes only the cgroup root.
    engine_mode : str | None, default="1"
        CODEGRAPH_ENGINE value; None leaves the harness value unchanged.
    user : str | None, default=None
        ``User`` override; None reports the substituted engine user.
    """

    active_state: str = "active"
    load_state: str = "loaded"
    main_pid: str | None = None
    control_group: str | None = None
    engine_mode: str | None = "1"
    user: str | None = None


def _run_git(arguments: cabc.Sequence[str], *, cwd: pathlib.Path | None = None) -> None:
    """Run Git with a clean repository-selection environment."""
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("GIT_")
    }
    environment.update({"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
    subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed Git argv.
        ["/usr/bin/git", *arguments],
        cwd=cwd,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    )


def create_git_repository(path: pathlib.Path) -> pathlib.Path:
    """Create a committed ordinary checkout at *path*.

    Parameters
    ----------
    path : pathlib.Path
        Repository directory to create. Parent directories may contain spaces.

    Returns
    -------
    pathlib.Path
        The committed repository root.
    """
    path.mkdir(parents=True, exist_ok=True)
    _run_git(["init", "--quiet", "--initial-branch=main", str(path)])
    _run_git(["config", "user.name", "Launcher Test"], cwd=path)
    _run_git(["config", "user.email", "launcher@example.invalid"], cwd=path)
    source = path / "src" / "main.py"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("print('fixture')\n", encoding="utf-8")
    _run_git(["add", "src/main.py"], cwd=path)
    _run_git(["commit", "--quiet", "-m", "Add fixture source"], cwd=path)
    return path.resolve()


def create_linked_worktree(
    path: pathlib.Path, *, branch: str = "linked"
) -> pathlib.Path:
    """Create a linked Git worktree, including its .git file entry.

    Parameters
    ----------
    path : pathlib.Path
        Destination directory for the additional worktree.
    branch : str, default="linked"
        New branch checked out by the linked worktree.

    Returns
    -------
    pathlib.Path
        The linked worktree root.

    Raises
    ------
    AssertionError
        If Git does not represent the linked worktree with a `.git` file.
    """
    owner = path.parent / "main repository"
    create_git_repository(owner)
    _run_git(["worktree", "add", "--quiet", "-b", branch, str(path)], cwd=owner)
    if not (path / ".git").is_file():
        raise AssertionError(LINKED_WORKTREE_GIT_ENTRY_ERROR)
    return path.resolve()


def create_bare_repository(path: pathlib.Path) -> pathlib.Path:
    """Create a bare repository for the outside-worktree contract tests.

    Parameters
    ----------
    path : pathlib.Path
        Bare repository directory to create.

    Returns
    -------
    pathlib.Path
        The bare repository path.
    """
    path.mkdir(parents=True, exist_ok=True)
    _run_git(["init", "--quiet", "--bare", str(path)])
    return path.resolve()


def configure_fake_systemctl(
    harness: LauncherHarness,
    *,
    pid: int,
    properties: dict[str, str] | None = None,
    runtime_state: str = "active",
) -> None:
    """Configure shared fake systemctl with one socket peer identity.

    Parameters
    ----------
    harness : LauncherHarness
        Isolated launcher paths returned by :func:`create_launcher_harness`.
    pid : int
        MainPID to report for the configured CodeGraph unit.
    properties : dict[str, str] | None, default=None
        Unit properties that override the active-service defaults.
    runtime_state : str, default="active"
        Role-harness runtime state used for ordinary systemctl probes.
    """
    unified = harness.environment.get(TEST_CGROUP_ENV)
    if unified is None:
        try:
            cgroup = pathlib.Path(f"/proc/{pid}/cgroup").read_text(encoding="ascii")
        except OSError:
            cgroup = ""
        unified = next(
            (line[3:] for line in cgroup.splitlines() if line.startswith("0::")),
            "",
        )
    show_properties = {
        "LoadState": "loaded",
        "ActiveState": "active",
        # The installed launcher's ENGINE_USER is substituted with the test
        # user, so the fake unit must report that user to pass the check.
        "User": pwd.getpwuid(os.getuid()).pw_name,
        "MainPID": str(pid),
        "ControlGroup": unified,
        **(properties or {}),
    }
    write_fake_systemctl(
        harness.fake_bin,
        harness.systemctl_log,
        options=FakeSystemctlOptions(
            runtime_state=runtime_state,
            show_properties=show_properties,
        ),
    )


def configure_engine(
    harness: LauncherHarness,
    process: subprocess.Popen[bytes],
    overrides: LauncherRunOverrides | None = None,
) -> None:
    """Set systemd properties for one running fixture engine process.

    Parameters
    ----------
    harness : LauncherHarness
        Isolated launcher paths returned by :func:`create_launcher_harness`.
    process : subprocess.Popen[bytes]
        Stand-in engine whose PID and cgroup the fake unit will report.
    overrides : LauncherRunOverrides | None, default=None
        Optional ActiveState, LoadState, MainPID, cgroup, or engine-mode values.
    """
    values = overrides or LauncherRunOverrides()
    properties: dict[str, str] = {
        "ActiveState": values.active_state,
        "LoadState": values.load_state,
        "MainPID": values.main_pid or str(process.pid),
    }
    if values.control_group is not None:
        properties["ControlGroup"] = values.control_group
    if values.user is not None:
        properties["User"] = values.user
    configure_fake_systemctl(harness, pid=process.pid, properties=properties)
    if values.engine_mode is not None:
        harness.environment["CODEGRAPH_ENGINE"] = values.engine_mode


def _engine_start_was_recorded(harness: LauncherHarness, pid: int) -> bool:
    """Return whether *pid* recorded its listener-ready event.

    Returns
    -------
    bool
        Whether the event log contains the listener-ready event for *pid*.
    """
    return any(
        event.get("event") == "start" and event.get("pid") == pid
        for event in read_engine_events(harness)
    )


def start_stand_in_engine(
    harness: LauncherHarness,
    *,
    close_on_connect: bool = False,
    close_after_attach: bool = False,
) -> subprocess.Popen[bytes]:
    """Start the harmless socket engine for one launcher test.

    Parameters
    ----------
    harness : LauncherHarness
        Isolated socket and event paths.
    close_on_connect : bool, default=False
        Close the first accepted connection without an attach frame.
    close_after_attach : bool, default=False
        Close each connection immediately after recording its attach frame.

    Returns
    -------
    subprocess.Popen[bytes]
        Running stand-in engine process. The caller must stop it.
    """
    process = _spawn_stand_in_engine(
        harness,
        close_on_connect=close_on_connect,
        close_after_attach=close_after_attach,
    )
    _wait_for_engine_start(harness, process)
    return process


def _spawn_stand_in_engine(
    harness: LauncherHarness,
    *,
    close_on_connect: bool,
    close_after_attach: bool,
) -> subprocess.Popen[bytes]:
    """Start the fixture subprocess with bounded, literal arguments.

    Returns
    -------
    subprocess.Popen[bytes]
        Running process whose socket readiness is checked by the caller.
    """
    command = [
        sys.executable,
        str(STAND_IN_ENGINE),
        "--serve",
        "--socket",
        str(harness.socket),
        "--events",
        str(harness.event_log),
    ]
    if close_on_connect:
        command.append("--close-on-connect")
    if close_after_attach:
        command.append("--close-after-attach")
    # This long-lived stand-in must remain available after the helper returns.
    stderr_path = harness.root / ENGINE_STDERR_FILENAME
    with stderr_path.open("wb") as stderr_output:
        return subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed fixture argv.
            command,
            cwd=REPO_ROOT,
            env=harness.environment,
            stdout=subprocess.DEVNULL,
            stderr=stderr_output,
        )


def _stand_in_stderr(harness: LauncherHarness) -> str:
    """Return fixture diagnostics captured without a back-pressured pipe.

    Returns
    -------
    str
        Captured fixture diagnostics, or an empty string when no file exists.
    """
    stderr_path = harness.root / ENGINE_STDERR_FILENAME
    if not stderr_path.exists():
        return ""
    return stderr_path.read_text(encoding="utf-8", errors="replace")


def _wait_for_engine_start(
    harness: LauncherHarness, process: subprocess.Popen[bytes]
) -> None:
    """Wait for the stand-in to record its bound socket or report failure.

    Raises
    ------
    AssertionError
        If the fixture process exits early or does not record its start event.
    """
    if _wait_for_engine_record(harness, process):
        return
    if process.poll() is not None:
        message = ENGINE_EXITED_BEFORE_BINDING + _stand_in_stderr(harness)
        raise AssertionError(message)
    _stop_engine_after_start_timeout(process)
    message = f"{ENGINE_DID_NOT_RECORD_START}: {_stand_in_stderr(harness)}"
    raise AssertionError(message)


def _wait_for_engine_record(
    harness: LauncherHarness,
    process: subprocess.Popen[bytes],
) -> bool:
    """Poll for the engine start event while its fixture process remains alive.

    Returns
    -------
    bool
        Whether the process recorded its socket start event before exiting.
    """
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and process.poll() is None:
        if _engine_start_was_recorded(harness, process.pid):
            return True
        time.sleep(0.01)
    return process.poll() is None and _engine_start_was_recorded(harness, process.pid)


def _stop_engine_after_start_timeout(
    process: subprocess.Popen[bytes],
) -> None:
    """Terminate a live fixture that never published its start event."""
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def stop_stand_in_engine(process: subprocess.Popen[bytes]) -> None:
    """Stop a fixture engine and require it to release its socket promptly."""
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
