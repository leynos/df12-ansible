"""Shared helpers for the CodeGraph telemetry tests.

The telemetry packages are installed beside their entry scripts and import one
another through that directory, so the tests put the role's ``files``
directory on ``sys.path`` the same way.
"""

from __future__ import annotations

import importlib
import io
import sys
import threading
import typing as typ

from conftest import REPO_ROOT

if typ.TYPE_CHECKING:
    import types

FILES_DIR = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools/files"
)

# The telemetry packages are imported at run time from the role's files
# directory, so their types are opaque to the checker; this alias records that
# once instead of repeating a bare ``Any`` at every test signature.
type Dynamic = typ.Any


def telemetry_module(package: str, name: str) -> types.ModuleType:
    """Import one module of an installed telemetry package.

    Parameters
    ----------
    package : str
        The package, such as ``"codegraph_telemetry"``.
    name : str
        The module within it, such as ``"schema"``.

    Returns
    -------
    types.ModuleType
        The imported module.
    """
    if str(FILES_DIR) not in sys.path:
        sys.path.insert(0, str(FILES_DIR))
    return importlib.import_module(f"{package}.{name}")


class RecordingSink:
    """A journal sink that keeps every datagram it is given."""

    def __init__(self, *, is_accepting: bool = True) -> None:
        """Accept or refuse every datagram."""
        self.payloads: list[bytes] = []
        self.is_accepting = is_accepting
        self.is_closed = False

    def send(self, payload: bytes) -> bool:
        """Record ``payload`` and report whether the sink accepts it.

        Returns
        -------
        bool
            The sink's configured acceptance.
        """
        self.payloads.append(payload)
        return self.is_accepting

    def close(self) -> None:
        """Record that the sink was closed."""
        self.is_closed = True

    def entries(self) -> list[dict[str, str]]:
        """Return each datagram as the field mapping journald would store.

        Returns
        -------
        list[dict[str, str]]
            One mapping per datagram, in send order.
        """
        return [
            dict(line.split("=", 1) for line in payload.decode().splitlines())
            for payload in self.payloads
        ]


ENGINE_UNIT = "codegraph-engine.service"
LIVENESS_UNIT = "codegraph-engine-liveness.service"
STARTED = "39f53479d3a045ac8e11786248231fbf"
STOPPED = "9d1aaa27d60140bd96365438aad20286"
RESTART_SCHEDULED = "5eb03494b6584870a536b337290809b3"
FAILURE_RESULT = "d9b373ed55a64feb8242e02dbe79a49c"


def systemd_entry(message_id: str, at: float, **extra: str) -> dict[str, object]:
    """Build a PID 1 job record for the engine unit as journalctl prints it.

    Returns
    -------
    dict[str, object]
        The entry, with ``extra`` fields overriding the defaults.
    """
    return {
        "MESSAGE_ID": message_id,
        "_PID": "1",
        "UNIT": ENGINE_UNIT,
        "__REALTIME_TIMESTAMP": str(round(at * 1_000_000)),
        "__CURSOR": f"cursor-{at}",
        **extra,
    }


def telemetry_entry(
    source: str,
    event: str,
    at: float,
    **fields: object,
) -> dict[str, object]:
    """Build a telemetry entry by running the real emitter, plus journald's fields.

    Keyword names that start with an underscore (``_uid``, ``_systemd_unit``)
    override the sender fields journald adds; they default to an unremarkable
    root login session. Every other keyword is a telemetry field.

    Returns
    -------
    dict[str, object]
        What ``journalctl --output=json`` would print for the record.
    """
    sink = RecordingSink()
    journal = telemetry_module("codegraph_telemetry", "journal")
    emitted = {k: v for k, v in fields.items() if not k.startswith("_")}
    journal.Emitter(sink).emit(source, event, **emitted)
    attested = {k.upper(): str(v) for k, v in fields.items() if k.startswith("_")}
    trusted = {"_UID": "0", "_SYSTEMD_UNIT": "session-1.scope", **attested}
    return {
        **sink.entries()[0],
        **trusted,
        "__REALTIME_TIMESTAMP": str(round(at * 1_000_000)),
        "__CURSOR": f"cursor-{at}",
    }


def liveness_entry(event: str, at: float, **fields: object) -> dict[str, object]:
    """Build a record the liveness unit's root process would have sent.

    Returns
    -------
    dict[str, object]
        The entry, attested as coming from the liveness unit.
    """
    return telemetry_entry("liveness", event, at, _systemd_unit=LIVENESS_UNIT, **fields)


class _HangingStream(io.BytesIO):
    """Serve canned output, then block at end of stream until killed."""

    def __init__(self, output: bytes, killed: threading.Event) -> None:
        """Serve ``output``, then wait on ``killed``."""
        super().__init__(output)
        self._killed = killed

    def readline(self, size: int | None = -1) -> bytes:
        """Read a line, blocking at the end like a stalled ``journalctl``.

        Returns
        -------
        bytes
            The next line, or empty once the process has been killed.
        """
        line = super().readline(size)
        if not line:
            self._killed.wait(timeout=5.0)
        return line


class HangingJournalProcess:
    """A ``journalctl`` stand-in that stalls after its output until killed."""

    def __init__(self, output: bytes) -> None:
        """Serve ``output`` and then hang."""
        self._killed = threading.Event()
        self.stdout: typ.IO[bytes] | None = _HangingStream(output, self._killed)
        self.is_killed = False

    def kill(self) -> None:
        """Record that the process was stopped, releasing a blocked read."""
        self.is_killed = True
        self._killed.set()

    def wait(self, timeout: float | None = None) -> int:
        """Return the status of a signalled process.

        Returns
        -------
        int
            ``-9`` once killed, else ``0``.
        """
        return -9 if self.is_killed else 0


class _CountingStream(io.BytesIO):
    """Serve canned output and remember how many bytes were read."""

    consumed = 0

    def readline(self, size: int | None = -1) -> bytes:
        """Read a line and count it.

        Returns
        -------
        bytes
            The next line.
        """
        line = super().readline(size)
        self.consumed += len(line)
        return line


class FakeJournalProcess:
    """A ``journalctl`` stand-in that serves canned output and a status."""

    def __init__(self, output: bytes, status: int = 0) -> None:
        """Serve ``output`` and exit with ``status``."""
        self.counter = _CountingStream(output)
        self.stdout: typ.IO[bytes] | None = self.counter
        self.status = status
        self.is_killed = False

    def kill(self) -> None:
        """Record that the process was stopped."""
        self.is_killed = True

    def wait(self, timeout: float | None = None) -> int:
        """Return the scripted status.

        Returns
        -------
        int
            ``-9`` once killed, as a signalled process reports.
        """
        return -9 if self.is_killed else self.status
