"""Switching the lease off and repairing the shim take turns under one lock.

Without it, a repair that had staged its shim could rename it over ``cargo``
after the role had switched leasing off. Each test makes the role meet a held
lock and watches for its ``flock`` command to sleep on it, so "it waits" is
observed rather than inferred from elapsed time.
"""

from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
import time
import typing as typ
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from rust_cleanup_lease_cargo_support import Home, build_home, write_executable

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# Generous: a converge on a loaded runner takes minutes, and a wrong result
# shows as a finished run long before this.
_DEADLINE_SECONDS = 600


@pytest.fixture
def home(tmp_path: Path) -> Home:
    """Return a leasing home whose Cargo rustup has just relinked.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory supplied by pytest.

    Returns
    -------
    Home
        A converged home after ``rustup self update``.
    """
    prepared = build_home(tmp_path)
    result = prepared.harness.converge(prepared.variables())
    assert result.is_successful(), result
    prepared.run_rustup("self", "update")
    return prepared


def _until(condition: cabc.Callable[[], bool], what: str) -> None:
    """Poll ``condition`` until it holds, failing after the deadline."""
    deadline = time.monotonic() + _DEADLINE_SECONDS
    while not condition():
        assert time.monotonic() < deadline, f"never saw {what}"
        time.sleep(0.05)


def _is_waiting_flock(process: Path, lock: Path) -> bool:
    """Say whether ``process`` is a ``flock`` command asleep with ``lock`` open."""
    try:
        words = (process / "cmdline").read_bytes().split(b"\0")
        if Path(os.fsdecode(words[0])).name != "flock":
            return False
        state = (process / "stat").read_text(encoding="utf-8").rpartition(") ")[2]
        return (
            os.fsencode(lock) in words
            and state.startswith("S")
            and any(held.samefile(lock) for held in (process / "fd").iterdir())
        )
    except OSError:
        return False


def _has_blocked_request(lock: Path) -> bool:
    """Say whether a ``flock`` command is waiting for ``lock``.

    ``/proc/locks`` cannot say this: it omits a lock whose acquiring process has
    exited, and the requests queued behind it, which is how the repair's
    ``flock 9`` holds the lock.
    """
    return any(
        _is_waiting_flock(process, lock) for process in Path("/proc").glob("[0-9]*")
    )


def _switch_off_waits_then_finishes(
    home: Home, release: cabc.Callable[[], object]
) -> None:
    """Switch leasing off against a held lock, then release it.

    The run must queue for the lock and be unfinished while it is held.
    """
    lock = home.libexec / "repair.lock"
    with ThreadPoolExecutor(max_workers=1) as pool:
        run = pool.submit(
            home.harness.converge, home.variables(rust_cleanup_lease_cargo=False)
        )
        try:
            _until(
                lambda: run.done() or _has_blocked_request(lock),
                "the role ask for the repair lock",
            )
            assert not run.done(), f"switching off did not wait: {run.result()}"
        finally:
            release()
        result = run.result(timeout=_DEADLINE_SECONDS)
    assert result.is_successful(), result


def _assert_switched_off(home: Home) -> None:
    """Require rustup's own link at the entry and no shim copy."""
    assert not (home.libexec / "cargo-lease-shim").exists(), "the shim copy was left"
    assert home.cargo.is_symlink(), "a shim was left at the Cargo entry"
    assert home.cargo.readlink() == Path("rustup"), "rustup's link is not there"


def test_switching_off_waits_for_the_repair_lock(home: Home) -> None:
    """A run that turns leasing off finishes only once the lock is free.

    Parameters
    ----------
    home : Home
        Fixture: a relinked leasing home.
    """
    with (home.libexec / "repair.lock").open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)

        _switch_off_waits_then_finishes(home, lambda: fcntl.flock(held, fcntl.LOCK_UN))

    _assert_switched_off(home)


def test_switching_off_waits_for_a_repair_that_has_staged_the_shim(
    home: Home,
) -> None:
    """A repair in progress finishes first, and its shim is then removed.

    Parameters
    ----------
    home : Home
        Fixture: a relinked leasing home.
    """
    staged = home.root / "staged"
    resume = home.root / "resume"
    os.mkfifo(resume)
    # A `cp` that says it has staged, then holds the repair until told.
    tools = home.root / "tools"
    write_executable(
        tools / "cp",
        f'#!/bin/sh\n/bin/cp "$@"\n: >"{staged}"\nread -r _ <"{resume}"\n',
    )
    with subprocess.Popen(
        ["/bin/sh", home.repair],
        env={**os.environ, "PATH": f"{tools}:{os.environ['PATH']}"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as repair:
        try:
            _until(staged.exists, "the repair stage the shim")

            _switch_off_waits_then_finishes(
                home, lambda: resume.write_text("go\n", encoding="utf-8")
            )

            _, errors = repair.communicate(timeout=_DEADLINE_SECONDS)
        finally:
            repair.kill()

    assert repair.returncode == 0, errors
    _assert_switched_off(home)


def test_a_repair_that_cannot_get_the_lock_says_so(home: Home) -> None:
    """One warning names the lock, the status fails and Cargo is left alone.

    Parameters
    ----------
    home : Home
        Fixture: a relinked leasing home.
    """
    lock = home.libexec / "repair.lock"
    script = home.repair.read_text(encoding="utf-8")
    assert "flock -w 60 9 " in script, "guard: the wait is written otherwise"
    hurried = home.root / "hurried-repair"
    hurried.write_text(script.replace("flock -w 60 9 ", "flock -w 1 9 "), "utf-8")

    with lock.open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        result = subprocess.run(
            ["/bin/sh", hurried], capture_output=True, text=True, check=False
        )

    assert (result.returncode, result.stderr) == (1, ""), "wrong outcome"
    assert result.stdout == (
        f"<4>rust-cleanup: cargo lease shim not restored at {home.cargo}: "
        f"the repair could not get its lock {lock}\n"
    ), result.stdout
    assert "lease shim replaced" not in result.stdout, "matches the drift search"
    assert home.cargo.samefile(home.rustup), "the entry was touched"


def test_a_repair_without_the_shim_copy_says_so_quietly(home: Home) -> None:
    """A switch-off in progress is normal: information, not a warning.

    Parameters
    ----------
    home : Home
        Fixture: a relinked leasing home.
    """
    copy = home.libexec / "cargo-lease-shim"
    copy.unlink()

    result = home.run_repair()

    assert (result.returncode, result.stderr) == (0, ""), "wrong outcome"
    assert result.stdout == (
        f"<6>rust-cleanup: nothing restored at {home.cargo}: the shim copy "
        f"{copy} is gone, as when leasing is switched off\n"
    ), result.stdout
    assert home.cargo.samefile(home.rustup), "the entry was touched"


def test_a_repair_holding_the_old_lock_is_still_waited_for(home: Home) -> None:
    """Switching off keeps the lock file, so a later switch-off waits on it too.

    A repair opens the lock file before it locks it. Were the file removed by a
    switch-off in between, the repair would lock a file that no later
    switch-off looks at.

    Parameters
    ----------
    home : Home
        Fixture: a relinked leasing home.
    """
    real_flock = shutil.which("flock")
    assert real_flock, "guard: the host has no flock"
    opened, staged = home.root / "opened", home.root / "staged"
    lock_now, finish = home.root / "lock-now", home.root / "finish"
    for gate in (lock_now, finish):
        os.mkfifo(gate)
    tools = home.root / "tools"
    write_executable(
        tools / "flock",
        f'#!/bin/sh\n: >"{opened}"\nread -r _ <"{lock_now}"\n'
        f'exec "{real_flock}" "$@"\n',
    )
    write_executable(
        tools / "cp",
        f'#!/bin/sh\n/bin/cp "$@"\n: >"{staged}"\nread -r _ <"{finish}"\n',
    )
    with subprocess.Popen(
        ["/bin/sh", home.repair],
        env={**os.environ, "PATH": f"{tools}:{os.environ['PATH']}"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as repair:
        try:
            _until(opened.exists, "the repair open the lock file")
            for leasing in (False, True):
                result = home.harness.converge(
                    home.variables(rust_cleanup_lease_cargo=leasing)
                )
                assert result.is_successful(), result
            home.run_rustup("self", "update")
            lock_now.write_text("go\n", encoding="utf-8")
            _until(staged.exists, "the repair stage the shim")

            _switch_off_waits_then_finishes(
                home, lambda: finish.write_text("go\n", encoding="utf-8")
            )

            _, errors = repair.communicate(timeout=_DEADLINE_SECONDS)
        finally:
            repair.kill()

    assert repair.returncode == 0, errors
    _assert_switched_off(home)
