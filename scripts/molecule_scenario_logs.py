"""Retain each scenario's output as a file under the run's log directory.

The scheduler decides which log a scenario needs; this module owns the host
side of that decision. Keeping the file-backed sink and store together leaves
:mod:`molecule_scenario_adapters` to compose the runtime from one adapter per
concern.
"""

import collections.abc as cabc
import typing as typ
from pathlib import Path

from molecule_scenario_protocols import LogSink


class _FileLogSink:
    """Write one retained scenario log through an open binary handle.

    The sink's protocol surface is the open handle itself: ``stream`` is the
    handle a child writes to, and ``close`` is the handle's own release. Both
    are bound to the handle rather than wrapped, so one object owns the file
    descriptor and cannot drift out of step with it.

    Notes
    -----
    The two members are declared on the class because an annotation attached to
    an assignment inside a constructor does not make the member visible to a
    protocol check, and an invisible member fails conformance.
    """

    stream: typ.IO[bytes]
    path: str
    close: cabc.Callable[[], None]

    def __init__(self, handle: typ.IO[bytes], path: str) -> None:
        """Own *handle*, the open log file retained at *path*."""
        self.stream = handle
        self.path = path
        self.close = handle.close

    def write_text(self, text: str) -> None:
        """Append *text* to the retained log and flush it."""
        self.stream.write(text.encode())
        self.stream.flush()


class PathLogStore:
    """Retain scenario logs as files under the run's log directory.

    Parameters
    ----------
    directory:
        Host directory the retained logs are written into, supplied by the
        composition root. The scheduler names a log; only this adapter turns a
        name into the location behind it.
    """

    def __init__(self, directory: str) -> None:
        """Bind the store to *directory*."""
        self._directory = Path(directory)

    def create_directory(self) -> None:
        """Create the log directory and its parents when they do not exist."""
        self._directory.mkdir(parents=True, exist_ok=True)

    def open_log(self, name: str) -> LogSink:
        """Open the log called *name*, truncating any earlier contents.

        Parameters
        ----------
        name
            Scenario name the scheduler wants a retained log for.

        Returns
        -------
        LogSink
            Sink that owns the opened log handle and reports its location.
        """
        path = self._path_for(name)
        return _FileLogSink(path.open("wb"), str(path))

    @staticmethod
    def read_log(path: str) -> str:
        """Return the retained contents of *path*.

        Parameters
        ----------
        path
            Location of the retained log to read.

        Returns
        -------
        str
            Log contents, with undecodable bytes replaced.

        Raises
        ------
        OSError
            If *path* cannot be read, which is the same fallibility
            ``Path.read_text`` carries: the file may be absent, or the process
            may not be permitted to open it.
        """  # ruff: ignore[docstring-extraneous-exception] - delegated read raises.
        return Path(path).read_text(encoding="utf-8", errors="replace")

    def _path_for(self, name: str) -> Path:
        """Return the retained location of the log called *name*.

        Returns
        -------
        Path
            Location the named log occupies under the run's log directory.
        """
        return self._directory / f"{name}.log"
