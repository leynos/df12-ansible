"""In-memory stand-ins for the scheduler's retained scenario logs.

The scheduler opens a scenario's log by name, hands the sink's stream to the
child, and reads the retained contents back when it reports a failure. These
fakes keep both halves in memory, so a simulated run never touches the
filesystem, and each scripted read failure reproduces the exact
:class:`OSError` a real store raises for an absent, unreadable, or
permission-denied log.

The fakes that model everything else the scheduler depends on live in
:mod:`molecule_scheduler_fakes`.
"""

import dataclasses
import typing as typ


@dataclasses.dataclass(slots=True)
class FakeLogStore:
    """Create and read retained logs in memory.

    Parameters
    ----------
    directory:
        Run directory the store was bound to, matching the production store's
        own binding, with no trailing separator.
    contents:
        Retained log lines per log location.
    directories:
        Directories the scheduler asked to create.
    failures:
        Logs the store must fail to read, mapped from location to the error the
        read raises. A real log can be absent, be a directory, or be unreadable,
        and each of those reaches the caller as a distinct :class:`OSError`, so
        the fake can reproduce all three.
    read_paths:
        Retained log paths the reporter read, in order. Tests use this to prove
        one failed log is read once for both context and tail output.
    """

    directory: str = "/fake/logs"
    contents: dict[str, list[str]] = dataclasses.field(default_factory=dict)
    directories: list[str] = dataclasses.field(default_factory=list)
    failures: dict[str, OSError] = dataclasses.field(default_factory=dict)
    read_paths: list[str] = dataclasses.field(default_factory=list)

    def create_directory(self) -> None:
        """Record that the run's log directory was created.

        Creation is idempotent, matching the production adapter, so a second
        call records nothing further.
        """
        if self.directory not in self.directories:
            self.directories.append(self.directory)

    def path_for(self, name: str) -> str:
        """Return the location the log called *name* is retained at.

        Returns
        -------
        str
            Location of one retained log, under the simulated directory.
        """
        return f"{self.directory}/{name}.log"

    def open_log(self, name: str) -> "FakeLogSink":
        """Open the log called *name*, discarding any earlier contents.

        Returns
        -------
        FakeLogSink
            Sink that owns the log's in-memory contents.
        """
        path = self.path_for(name)
        self.contents[path] = []
        return FakeLogSink(store=self, path=path)

    def read_log(self, path: str) -> str:
        """Return the retained contents of *path*.

        Returns
        -------
        str
            Retained contents, or an empty string when nothing was written.

        Raises
        ------
        OSError
            If *path* was scripted in :attr:`failures`, replaying the exact
            error the production store raises for an absent, unreadable, or
            permission-denied log.
        """  # ruff: ignore[docstring-extraneous-exception] - replay raises the error.
        self.read_paths.append(path)
        if path in self.failures:
            raise self.failures[path]
        return "".join(self.contents.get(path, []))


@dataclasses.dataclass(slots=True)
class FakeLogSink:
    """Append-only in-memory scenario log."""

    store: FakeLogStore
    path: str
    closed: bool = False

    @property
    def stream(self) -> typ.IO[bytes]:
        """Binary stream handed to a child's stdout.

        Returns
        -------
        typ.IO[bytes]
            Stream that appends to this log.
        """
        return typ.cast("typ.IO[bytes]", FakeStream(self))

    def write_text(self, text: str) -> None:
        """Append *text* to the retained log.

        Raises
        ------
        RuntimeError
            If the log was already closed, which would mean the scheduler
            wrote to a released handle.
        """
        if self.closed:
            message = f"the scheduler wrote to a closed log: {self.path}"
            raise RuntimeError(message)
        self.store.contents[self.path].append(text)

    def close(self) -> None:
        """Release the log handle."""
        self.closed = True


@dataclasses.dataclass(slots=True)
class FakeStream:
    """Binary stream that appends decoded text to a retained log."""

    log: FakeLogSink

    def write(self, data: bytes) -> int:
        """Append *data* to the retained log.

        Returns
        -------
        int
            Number of bytes accepted.
        """
        self.log.write_text(data.decode())
        return len(data)
