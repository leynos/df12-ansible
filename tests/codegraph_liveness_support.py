"""Shared fixtures for the CodeGraph engine liveness check's tests.

The check is installed beside its entry script and imports its package through
that script's directory, so the tests put the role's ``files`` directory on
``sys.path`` the same way. :class:`ScriptedEngine` stands in for the engine on a
real Unix socket, and :class:`FakeHost` records every effect the decision has,
so the decision is checked without systemd, root or a running engine.
"""

from __future__ import annotations

import contextlib
import importlib
import json
import shutil
import socket
import sys
import tempfile
import threading
import typing as typ

from conftest import REPO_ROOT

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import types

FILES_DIR = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools/files"
)
ENTRY_SCRIPT = FILES_DIR / "codegraph-engine-liveness"
UNIT = "codegraph-engine.service"
ENGINE_PID = 4242
# Engine uptime at the first reading, comfortably past any test's grace period.
SETTLED_UPTIME = 3600.0

WORKSPACE = "/opt/codegraph/liveness-probe"
CLI_ARGV = [
    "--unit=codegraph-engine.service",
    "--socket=/run/codegraph/cg-engine.sock",
    f"--workspace={WORKSPACE}",
    "--timeout=60",
    "--attempts=3",
    "--retry-delay=30",
    "--startup-grace=600",
    "--max-restarts=3",
    "--restart-window=3600",
    "--state=/var/lib/codegraph-liveness/restarts.json",
]


def liveness_module(name: str) -> types.ModuleType:
    """Import one module of the installed ``codegraph_liveness`` package.

    Parameters
    ----------
    name : str
        The module's name within the package, such as ``"check"``.

    Returns
    -------
    types.ModuleType
        The imported module.
    """
    if str(FILES_DIR) not in sys.path:
        sys.path.insert(0, str(FILES_DIR))
    return importlib.import_module(f"codegraph_liveness.{name}")


class ScriptedEngine:
    """A stand-in engine socket that answers each client with one script.

    The script receives the connected socket and the frames read so far, and
    decides what the engine does: answer, stay silent, hang up, or misbehave.
    """

    def __init__(
        self, script: cabc.Callable[[socket.socket, list[dict[str, object]]], None]
    ) -> None:
        """Bind a listening socket in a short private directory."""
        # AF_UNIX paths are limited to 108 bytes, which a nested pytest
        # `tmp_path` can exceed, so the socket lives in its own short directory.
        self._directory = tempfile.mkdtemp(prefix="cgl-")
        self.path = f"{self._directory}/engine.sock"
        self._listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._listener.bind(self.path)
        self._listener.listen()
        self._script = script
        self._is_stopping = threading.Event()
        self.frames: list[dict[str, object]] = []
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        """Accept clients until :meth:`close` asks the thread to stop."""
        while True:
            try:
                connection, _address = self._listener.accept()
            except OSError:
                return
            with connection:
                if self._is_stopping.is_set():
                    return
                self._script(connection, self._read_frames(connection))

    def _read_frames(self, connection: socket.socket) -> list[dict[str, object]]:
        """Read the client's attach frame and ``initialize`` request.

        Returns
        -------
        list[dict[str, object]]
            Every decoded frame the client sent, in order.
        """
        buffer = b""
        with connection.makefile("rb") as stream:
            for _ in range(2):
                line = stream.readline()
                if not line:
                    break
                buffer += line
        frames = [json.loads(line) for line in buffer.splitlines() if line]
        self.frames.extend(frames)
        return frames

    def close(self) -> None:
        """Stop the serving thread, then remove the socket and its directory.

        Closing a listener from another thread does not wake an ``accept()``
        already blocked on it, so a throwaway client connects to wake it once
        the stop flag is set. The thread is joined before anything it may still
        use is removed.
        """
        self._is_stopping.set()
        with (
            contextlib.suppress(OSError),
            socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as waker,
        ):
            waker.connect(self.path)
        self._thread.join(timeout=5)
        self._listener.close()
        shutil.rmtree(self._directory, ignore_errors=True)


@contextlib.contextmanager
def scripted_engine(
    script: cabc.Callable[[socket.socket, list[dict[str, object]]], None],
) -> cabc.Iterator[ScriptedEngine]:
    """Run a :class:`ScriptedEngine` for the duration of a ``with`` block.

    Yields
    ------
    ScriptedEngine
        The running stand-in engine.
    """
    engine = ScriptedEngine(script)
    try:
        yield engine
    finally:
        engine.close()


def show_output(
    *, active: bool = True, pid: int = ENGINE_PID, uptime: float = SETTLED_UPTIME
) -> str:
    """Render ``systemctl show`` output for an engine at monotonic time 10000.

    Returns
    -------
    str
        The three properties the adapter reads, one per line.
    """
    entered_usec = round((10_000.0 - uptime) * 1_000_000)
    return (
        f"ActiveState={'active' if active else 'inactive'}\n"
        f"MainPID={pid if active else 0}\n"
        f"ActiveEnterTimestampMonotonic={entered_usec}\n"
    )


def engine_state(
    *, active: bool = True, pid: int = ENGINE_PID, uptime: float = SETTLED_UPTIME
) -> object:
    """Build the decision's view of an engine unit.

    Returns
    -------
    object
        A ``check.EngineState``; an inactive engine has no main PID.
    """
    check = liveness_module("check")
    return check.EngineState(active, pid if active else 0, uptime)


class FakeHost:
    """Implements every port of one check in memory and records its effects.

    ``states`` are returned by successive engine readings, the last one
    repeating; ``probes`` are returned by successive probes, likewise.
    ``history`` is what the restart history reads as, and ``failing`` names
    the effects that fail: ``"restart"``, ``"save"`` or both.
    """

    def __init__(
        self,
        *,
        states: list[object | None],
        probes: list[str | None],
        history: object | None = None,
        failing: frozenset[str] = frozenset(),
    ) -> None:
        """Script the host's answers."""
        policy = liveness_module("policy")
        # The package is imported at run time, so its types are opaque here.
        read: typ.Any = policy.HistoryRead([], None) if history is None else history
        self._states = states
        self._probes = probes
        self._failing = failing
        self._history_problem = read.problem
        self.recorded = list(read.restarts)
        self.saved: list[float] | None = None
        self.state_reads = 0
        self.restarts = 0
        self.probe_calls: list[float] = []
        self.sleeps: list[float] = []

    def state(self) -> object | None:
        """Return the next scripted engine state.

        Returns
        -------
        object | None
            A ``check.EngineState``, or ``None`` for an unreadable unit.
        """
        self.state_reads += 1
        return self._states[min(len(self._states), self.state_reads) - 1]

    def restart(self) -> bool:
        """Record a restart.

        Returns
        -------
        bool
            The scripted restart result.
        """
        self.restarts += 1
        return "restart" not in self._failing

    def probe(self, timeout: float) -> str | None:
        """Return the next scripted probe verdict.

        Returns
        -------
        str | None
            ``None`` for an answered probe, else a failure category.
        """
        self.probe_calls.append(timeout)
        return self._probes[min(len(self._probes), len(self.probe_calls)) - 1]

    def load(self) -> object:
        """Return the scripted restart history.

        Returns
        -------
        object
            A ``policy.HistoryRead``.
        """
        policy = liveness_module("policy")
        return policy.HistoryRead(list(self.recorded), self._history_problem)

    def save(self, history: list[float]) -> bool:
        """Record a history write.

        Returns
        -------
        bool
            The scripted write result; a failed write keeps the old history.
        """
        if "save" in self._failing:
            return False
        self.saved = list(history)
        self.recorded = list(history)
        return True

    def boundaries(self) -> object:
        """Build the check's ``Boundaries`` around this host.

        Returns
        -------
        object
            A ``Boundaries`` whose monotonic clock reads 10000 and whose wall
            clock reads 1,000,000.
        """
        check = liveness_module("check")
        clocks = check.Clocks(lambda: 10_000.0, lambda: 1_000_000.0, self.sleeps.append)
        return check.Boundaries(self, clocks, self.probe, self)


def settings(**overrides: object) -> object:
    """Build check settings with the role's default thresholds.

    Returns
    -------
    object
        A ``Settings`` with ``overrides`` applied.
    """
    check = liveness_module("check")
    values: dict[str, object] = {
        "timeout": 60.0,
        "attempts": 3,
        "retry_delay": 30.0,
        "startup_grace": 600.0,
        "max_restarts": 3,
        "restart_window": 3600.0,
    } | overrides
    return check.Settings(**values)
