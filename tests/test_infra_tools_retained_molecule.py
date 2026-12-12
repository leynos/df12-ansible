"""Tests for the retained-instance Molecule runner.

The runner executes one Molecule action at a time on the retained container.
These cases cover the contracts the live scenarios cannot: an action that
outlives its bound, is cancelled, or leaves a child behind must take every
process it started with it.
"""

from __future__ import annotations

import dataclasses
import os
import signal
import subprocess
import threading
import time
import typing as typ
from pathlib import Path

import infra_tools_retained_cancellation as cancellation_module
import infra_tools_retained_molecule as molecule_module
import pytest
from infra_tools_retained_molecule import MoleculeRunner

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from infra_tools_retained_cancellation import SignalHandler

FAKE_MOLECULE = """#!/usr/bin/env python3
import os
import subprocess
import sys
import time
from pathlib import Path

child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
Path(os.environ["FAKE_PIDS"]).write_text(f"{os.getpid()} {child.pid}")
while True:
    time.sleep(1)
"""

LEADER_EXITS_EARLY = """#!/usr/bin/env python3
import os
import subprocess
import sys
from pathlib import Path

child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
Path(os.environ["FAKE_PIDS"]).write_text(str(child.pid))
"""


@dataclasses.dataclass(frozen=True, slots=True)
class Prepared:
    """A fake Molecule action bound to its private files."""

    script: Path
    base_config: Path
    pids_file: Path
    runner: MoleculeRunner


def _prepared(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    body: str,
    *,
    timeout: float | None = None,
) -> Prepared:
    """Write *body* as the fake Molecule and bind a runner to it."""
    script = tmp_path / "molecule"
    script.write_text(body, encoding="utf-8")
    script.chmod(0o755)
    pids_file = tmp_path / "pids"
    monkeypatch.setenv("FAKE_PIDS", str(pids_file))
    base_config = tmp_path / "base.yml"
    base_config.write_text("---\n", encoding="utf-8")
    if timeout is not None:
        monkeypatch.setattr(molecule_module, "MOLECULE_TIMEOUT_SECONDS", timeout)
    runner = MoleculeRunner(
        command=str(script),
        role_directory=tmp_path,
        scenario="rocky10",
        driver="podman",
    )
    return Prepared(script, base_config, pids_file, runner)


def _signal_when_ready(installed: threading.Event, pids_file: Path) -> None:
    """Send SIGINT once the handler owns a started action."""
    assert installed.wait(10), "the runner must install its handler"
    deadline = time.monotonic() + 10
    while not pids_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert pids_file.exists(), "the fake action must start before the signal"
    os.kill(os.getpid(), signal.SIGINT)


def _alive(pid: int) -> bool:
    """Report whether *pid* is running rather than an unreaped zombie."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except (FileNotFoundError, ProcessLookupError):
        return False
    # The comm field may contain spaces and parentheses, so the state is the
    # first character after the final ") ".
    _, _, remainder = stat.rpartition(") ")
    return remainder[:1] not in {"", "Z", "X"}


def _recorded_pids(pids_file: Path) -> list[int]:
    """Return the process ids the fake recorded."""
    return [int(pid) for pid in pids_file.read_text(encoding="utf-8").split()]


def _await_reaped(pids: list[int]) -> None:
    """Fail unless every recorded process has gone."""
    deadline = time.monotonic() + 10
    while any(_alive(pid) for pid in pids) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not any(_alive(pid) for pid in pids), (
        f"the action must reap its whole process group, but {pids} are still alive"
    )


def test_a_timed_out_action_reaps_its_process_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An action that outlives its bound must leave no process behind."""
    prepared = _prepared(tmp_path, monkeypatch, FAKE_MOLECULE, timeout=1.0)

    with pytest.raises(AssertionError, match="did not complete"):
        prepared.runner.run("prepare", prepared.base_config)

    recorded = _recorded_pids(prepared.pids_file)
    assert len(recorded) == 2, "the fake must record its own and its child's pid"
    _await_reaped(recorded)


def test_an_interrupt_queued_behind_the_mask_is_owned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A signal pending across the ownership transition is still reaped."""
    prepared = _prepared(tmp_path, monkeypatch, FAKE_MOLECULE)
    real_mask = cancellation_module.signal.pthread_sigmask
    queued = {"done": False}

    def mask_with_pending(how: int, mask: cabc.Iterable[int]) -> set[int]:
        """Queue SIGINT while it is still blocked, then unmask normally."""
        if how == signal.SIG_SETMASK and not queued["done"]:
            queued["done"] = True
            os.kill(os.getpid(), signal.SIGINT)
        return real_mask(how, mask)

    monkeypatch.setattr(
        cancellation_module.signal, "pthread_sigmask", mask_with_pending
    )
    previous = signal.getsignal(signal.SIGINT)

    with pytest.raises(SystemExit) as cancelled:
        prepared.runner.run("prepare", prepared.base_config)

    assert queued["done"], "the unmask transition must have been exercised"
    assert cancelled.value.code == 128 + signal.SIGINT, (
        "the pending signal must exit as cancelled"
    )
    assert signal.getsignal(signal.SIGINT) is previous, (
        "the previous SIGINT handler must be restored"
    )
    if prepared.pids_file.exists():
        recorded = _recorded_pids(prepared.pids_file)
        assert len(recorded) == 2, "the fake records both pids together"
        _await_reaped(recorded)
    survivors = subprocess.run(
        ["pgrep", "-f", str(prepared.script)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert survivors.returncode != 0, (
        f"the queued interrupt must leave no Molecule process: {survivors.stdout!r}"
    )


def test_a_child_holding_the_pipes_is_still_reaped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An exited leader's child must not keep the action alive or survive it."""
    prepared = _prepared(tmp_path, monkeypatch, LEADER_EXITS_EARLY, timeout=1.0)

    with pytest.raises(AssertionError, match="did not complete"):
        prepared.runner.run("prepare", prepared.base_config)

    child = int(prepared.pids_file.read_text(encoding="utf-8").strip())
    _await_reaped([child])


def test_an_interrupted_action_stops_its_detached_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An interrupt must stop the detached session before the runner exits."""
    # Well above the handshake bound, so a broken handshake fails this test in
    # half a minute rather than waiting out the production timeout.
    prepared = _prepared(tmp_path, monkeypatch, FAKE_MOLECULE, timeout=30.0)
    # Signal only once the runner owns the action: a signal before the handler
    # is installed would interrupt pytest itself rather than the action.
    installed = threading.Event()
    watch = cancellation_module.watch_interrupts

    def watch_and_signal(
        process: subprocess.Popen[str],
    ) -> dict[int, SignalHandler]:
        """Install the real handler and release the signal sender."""
        previous = watch(process)
        installed.set()
        return previous

    monkeypatch.setattr(cancellation_module, "watch_interrupts", watch_and_signal)
    timer = threading.Timer(0.0, _signal_when_ready, (installed, prepared.pids_file))
    timer.start()
    try:
        with pytest.raises(SystemExit):
            prepared.runner.run("prepare", prepared.base_config)
    finally:
        timer.cancel()
        timer.join()

    recorded = _recorded_pids(prepared.pids_file)
    assert len(recorded) == 2, "the fake must record its own and its child's pid"
    _await_reaped(recorded)
