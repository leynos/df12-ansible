"""Fixtures for the journald flush recovery script's tests.

The script reads real paths and runs ``systemctl``, ``systemd-analyze`` and
``journalctl``. The tests give it a temporary tree for the paths and a fake
command runner for the three tools, so every branch of the decision and of the
flush's aftermath is reachable without a journald. The Molecule scenario runs
the same script against a real journald.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import sys
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import types

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/system"
    / "files/journald_flush_recovery.py"
)
MIB = 1024 * 1024
GIB = 1024 * MIB


SCRIPT_DIRECTORY = SCRIPT.parent


def load_script() -> types.ModuleType:
    """Load the script as a module without leaving a bytecode cache beside it.

    Returns
    -------
    types.ModuleType
        The imported script.

    Raises
    ------
    ImportError
        If the script cannot be found.
    """
    spec = importlib.util.spec_from_file_location("journald_flush_recovery", SCRIPT)
    if spec is None or spec.loader is None:
        message = f"cannot import {SCRIPT}"
        raise ImportError(message)
    # The entry script imports its sibling modules by bare name, as it does when
    # installed, so their directory must be on the path.
    if str(SCRIPT_DIRECTORY) not in sys.path:
        sys.path.insert(0, str(SCRIPT_DIRECTORY))
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve string annotations through the module registry.
    sys.modules[spec.name] = module
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def sparse(path: Path, size: int) -> None:
    """Create a file of logical size *size* without writing its contents.

    Parameters
    ----------
    path : Path
        The file to create or replace.
    size : int
        Its length in bytes.
    """
    with path.open("wb") as handle:
        handle.truncate(size)


@dataclasses.dataclass(slots=True)
class Result:
    """The outcome a fake command reports."""

    returncode: int = 0
    stdout: str = ""
    stderr: str = ""


@dataclasses.dataclass(slots=True)
class FakeHost:
    """A tree of paths plus the commands the script may run.

    Attributes
    ----------
    root : Path
        The temporary directory standing in for ``/``.
    config : str
        What ``systemd-analyze cat-config`` prints.
    boot_flush : str
        The ``ActiveState`` of ``systemd-journal-flush.service``.
    invocations : list[str]
        The ``InvocationID`` values journald reports, one per query.
    flush : typ.Callable[[FakeHost], Result]
        What ``journalctl --flush`` does to the tree and reports.
    calls : list[list[str]]
        Every command the script ran.
    free : int
        Bytes available to unprivileged users on the journal's file system.
    total : int
        The file system's size in bytes.
    now : float
        The wall clock, in seconds.
    machine_id : str
        The machine ID, which names the default journal's runtime directory.
    vacuum : typ.Callable[[FakeHost, list[str]], Result]
        What ``journalctl --vacuum-size`` does to the tree and reports.
    config_result : Result | None
        When set, what ``systemd-analyze cat-config`` reports instead of *config*.
    lines : list[tuple[int, str]]
        Every log line the script emitted, as ``(priority, text)``.
    """

    root: Path
    config: str = "[Journal]\nStorage=persistent\nSystemKeepFree=100G\n"
    boot_flush: str = "active"
    invocations: list[str] = dataclasses.field(default_factory=lambda: ["one"])
    flush: cabc.Callable[[FakeHost], Result] = dataclasses.field(
        default=lambda host: host.complete_flush()
    )
    calls: list[list[str]] = dataclasses.field(default_factory=list)
    config_result: Result | None = None
    free: int = 500 * GIB
    total: int = 1024 * GIB
    now: float = 1_000_000.0
    lines: list[tuple[int, str]] = dataclasses.field(default_factory=list)
    machine_id: str = "0123456789abcdef0123456789abcdef"
    vacuum: cabc.Callable[[FakeHost, list[str]], Result] = dataclasses.field(
        default=lambda host, argv: host.complete_vacuum(argv)
    )

    @property
    def machine(self) -> Path:
        """The default journal's runtime directory."""
        return self.runtime / self.machine_id

    @property
    def runtime(self) -> Path:
        """The runtime journal root."""
        return self.root / "run/log/journal"

    @property
    def persistent(self) -> Path:
        """The persistent journal root."""
        return self.root / "var/log/journal"

    @property
    def flag(self) -> Path:
        """The file journald creates after a flush."""
        return self.root / "run/systemd/journal/flushed"

    @property
    def state(self) -> Path:
        """The script's state directory."""
        return self.root / "state"

    def stick(self, runtime_bytes: int = 4 * MIB) -> None:
        """Put the tree in the memory-only state: no flag, a runtime journal."""
        self.persistent.mkdir(parents=True, exist_ok=True)
        self.machine.mkdir(parents=True, exist_ok=True)
        self.machine_id_file.parent.mkdir(parents=True, exist_ok=True)
        self.machine_id_file.write_text(f"{self.machine_id}\n", encoding="utf-8")
        sparse(self.machine / "system.journal", runtime_bytes)
        self.flag.unlink(missing_ok=True)

    def settle(self, age: float = 60.0) -> None:
        """Record that room has been there for *age* seconds.

        Parameters
        ----------
        age : float
            How long ago the script first saw enough room, in seconds.
        """
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "room").write_text(f"{self.now - age}\n", encoding="utf-8")

    def add_archived(self, name: str, size: int) -> Path:
        """Add an archived runtime journal file and return its path.

        Returns
        -------
        Path
            The new file.
        """
        path = self.machine / name
        sparse(path, size)
        return path

    def add_namespace(self, namespace: str, size: int) -> Path:
        """Add a namespace journal file beside the default journal's directory.

        Returns
        -------
        Path
            The new file.
        """
        directory = self.runtime / f"{self.machine_id}.{namespace}"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "system.journal"
        sparse(path, size)
        return path

    @property
    def machine_id_file(self) -> Path:
        """The file holding the machine ID."""
        return self.root / "etc/machine-id"

    def complete_flush(self) -> Result:
        """Do what a successful flush does to the tree.

        Returns
        -------
        Result
            A successful outcome.
        """
        for path in self.machine.glob("*.journal"):
            path.unlink()
        self.flag.parent.mkdir(parents=True, exist_ok=True)
        self.flag.touch()
        return Result()

    def environment(self, module: types.ModuleType) -> object:
        """Build the script's environment over this tree and these fakes.

        Parameters
        ----------
        module : types.ModuleType
            The loaded script.

        Returns
        -------
        object
            An ``Environment`` for ``module.run``.
        """
        paths = module.Paths(
            runtime_root=self.runtime,
            persistent_dir=self.persistent,
            flag=self.flag,
            state_dir=self.state,
            machine_id_file=self.machine_id_file,
        )
        return module.Environment(
            paths=paths,
            runner=self.runner,
            free_space=lambda _path: (self.free, self.total),
            now=lambda: self.now,
            emit=lambda priority, text: self.lines.append((priority, text)),
            sleep=lambda _seconds: None,
        )

    def messages(self, priority: int | None = None) -> list[str]:
        """Return the emitted lines, optionally only those of one priority.

        Returns
        -------
        list[str]
            The matching lines.
        """
        return [t for p, t in self.lines if priority is None or p == priority]

    def runner(self, argv: list[str], timeout: float) -> Result:
        """Answer one command the way the real tool would.

        Returns
        -------
        Result
            The canned or simulated outcome.
        """
        del timeout
        self.calls.append(list(argv))
        if argv[:2] == ["systemd-analyze", "cat-config"]:
            return self.config_result or Result(stdout=self.config)
        if argv[0] == "systemctl" and any("ActiveState" in a for a in argv):
            return Result(stdout=f"{self.boot_flush}\n")
        if argv[0] == "systemctl" and any("InvocationID" in a for a in argv):
            value = (
                self.invocations.pop(0)
                if len(self.invocations) > 1
                else (self.invocations[0])
            )
            return Result(stdout=f"{value}\n")
        if argv[0] == "journalctl" and "--flush" in argv:
            return self.flush(self)
        if argv[0] == "journalctl" and any(a.startswith("--vacuum-size") for a in argv):
            return self.vacuum(self, argv)
        return Result(returncode=127, stderr=f"unexpected command {argv}")

    def complete_vacuum(self, argv: list[str]) -> Result:
        """Delete the oldest archived runtime files down to the size asked for.

        Returns
        -------
        Result
            A successful outcome.
        """
        limit = next(
            int(a.split("=", 1)[1].rstrip("B")) for a in argv if "--vacuum-size" in a
        )
        files = sorted(self.machine.glob("system@*.journal"), key=lambda p: p.name)
        total = sum(p.stat().st_size for p in self.machine.glob("*.journal"))
        for path in files:
            if total <= limit:
                break
            total -= path.stat().st_size
            path.unlink()
        return Result()

    def calls_to(self, program: str, word: str) -> list[list[str]]:
        """Return the recorded commands to *program* that include *word*.

        Returns
        -------
        list[list[str]]
            The matching commands.
        """
        return [c for c in self.calls if c[0] == program and word in " ".join(c)]
