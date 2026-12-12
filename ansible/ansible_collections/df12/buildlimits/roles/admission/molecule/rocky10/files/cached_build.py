"""Drive the cached-work incident both recovery exercises start from.

The operator-driven exercise in ``cached_wait.py`` and the automatic one in
``cached_starved.py`` must begin from the *same* state, or their evidence
would not describe the same fault. The machinery here is therefore shared:
starting a build whose cached work waits on its own jobserver FIFO, letting
the cache spawn a blocking compiler, killing the caller so the visible root
survives, and queueing one more requester behind the tokens the killed builds
retain.

Nothing here decides whether recovery happened. That is each driver's own
question, and their answers deliberately differ: one waits for the operator's
command, the other for the supervisor's own starvation trigger.

The status predicates, the settle wait and the transport live in
``cached_wait_status``. Every module here is copied into the same fixture
directory, so the imports resolve through the script's own directory.
"""

from __future__ import annotations

import contextlib
import os
import resource
import shlex
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import] - drives the adapter under test.
import time
from pathlib import Path

from cached_wait_status import RecoveryError, draining, retained, status, wait_for

# This fixture's own soft open-file limit. The scenario pins the supervisor at
# 65536, so anything at or below its hard limit is admitted; 1024 matches the
# disposable caller limit the playbook uses for its other adapter invocations.
_SOFT_DESCRIPTOR_LIMIT = 1024

# The compiler blocks inside the managed cache after the caller is killed, so
# attribution can see one orphaned root per retained group; invisible accepted
# work is deliberately released by the pinned package's attribution rule. How
# long it blocks is the caller's choice: an operator-driven stop does not wait
# for the roots, while the automatic stop must still see one after its
# 600-second visible-root grace or attribution retires the work instead.
_DEFAULT_BLOCK_SECONDS = 330.0
_BLOCKING_COMPILER = (
    "#!/bin/sh\nprintf '%s\\n' \"$$\" > {marker}\nexec sleep {seconds}\n"
)

# Adapter diagnostics stay reachable after the process ends, keyed by the
# process object so a later refusal() can explain a failed wait.
_DIAGNOSTICS: dict[subprocess.Popen[bytes], Path] = {}


def start(
    adapter: str,
    work: Path,
    jobserver: str | None,
    *,
    block_seconds: float | None = None,
) -> subprocess.Popen[bytes]:
    """Start one build, optionally waiting on its own jobserver FIFO.

    Standard error is a pipe rather than a discard, because a refused request
    never reaches a pre-spawn wait and the adapter's own message is the only
    explanation available. It writes to a file rather than a pipe: while
    queued, the adapter emits heartbeat lines, and a pipe nobody drains can
    fill and block the build the exercise is waiting on.

    Parameters
    ----------
    adapter : str
        The admission adapter to run.
    work : Path
        The build's working directory, which outlives this fixture; the
        inherited directory would belong to the exercise rather than to the
        requester it is meant to represent.
    jobserver : str | None
        The FIFO this build's cache work waits on, when it has one.
    block_seconds : float or None
        How long the compiler must block inside the server after the caller is
        killed, leaving one visible root for attribution to retain; ``None``
        runs the compiler straight through.

    Returns
    -------
    subprocess.Popen[bytes]
        The running build.
    """
    compiler = "/bin/true"
    if jobserver is not None and block_seconds is not None:
        path = work / f"blocking-compiler-{Path(jobserver).name}"
        path.write_text(
            _BLOCKING_COMPILER.format(
                marker=shlex.quote(f"{jobserver}.compiler"),
                seconds=int(block_seconds),
            ),
            encoding="utf-8",
        )
        path.chmod(0o755)
        compiler = str(path)
    env = dict(os.environ)
    if jobserver is not None:
        env["FAKE_SCCACHE_JOBSERVER"] = jobserver
    diagnostics = work / f"adapter-stderr-{time.monotonic_ns()}.log"
    with diagnostics.open("wb") as stream:
        process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed fixture argv, no shell.
            [adapter, compiler],
            cwd=work,
            env=env,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stream,
        )
    # The child inherited the descriptor; the file stays readable after exit.
    _DIAGNOSTICS[process] = diagnostics
    return process


def stop(process: subprocess.Popen[bytes]) -> None:
    """Kill a build's whole session and reap it.

    Parameters
    ----------
    process : subprocess.Popen[bytes]
        The build to kill.
    """
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=30)


def _adapter_stderr(process: subprocess.Popen[bytes]) -> str:
    """Read the diagnostics an adapter wrote, if the file is still readable.

    Returns
    -------
    str
        The recorded diagnostic text, or empty when none was retained.
    """
    path = _DIAGNOSTICS.get(process)
    if path is None:
        return ""
    with contextlib.suppress(OSError):
        return path.read_text(encoding="utf-8", errors="replace").strip()
    return ""


def refusal(process: subprocess.Popen[bytes]) -> str:
    """Explain a build that ended without reaching its wait.

    Parameters
    ----------
    process : subprocess.Popen[bytes]
        The build to explain.

    Returns
    -------
    str
        The build's exit status and the adapter's standard error, which for a
        refused request carries the supervisor's reason without any request
        environment being reproduced here.
    """
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        stop(process)
        return "the build is still running without reaching its wait"
    return f"returncode={process.returncode}, stderr={_adapter_stderr(process)!r}"


def _release_slot(jobserver: str) -> None:
    """Give the blocked server its slot so the compiler becomes visible."""
    descriptor = os.open(jobserver, os.O_RDWR | os.O_NONBLOCK)
    try:
        os.write(descriptor, b"+")
    finally:
        os.close(descriptor)


def detach(
    adapter: str,
    work: Path,
    builds: int,
    *,
    block_seconds: float = _DEFAULT_BLOCK_SECONDS,
) -> None:
    """Kill every waited build after its blocking compiler has spawned.

    Each jobserver FIFO is created and opened read-write here. The caller
    waits before the server spawns, so the fixture gives the slot back and
    waits for the compiler's PID marker before killing the caller; the orphan
    remains as one visible root for attribution to retain. The descriptors are
    deliberately never closed, so the FIFO keeps its bytes for the exercise.

    Parameters
    ----------
    adapter : str
        The admission adapter to run.
    work : Path
        The working directory every build runs in.
    builds : int
        The number of builds to start and kill.
    block_seconds : float
        How long each visible compiler keeps running after its caller dies.

    Raises
    ------
    RecoveryError
        If a build never reaches its pre-spawn wait, which would make every
        later observation meaningless.
    """
    for index in range(builds):
        jobserver = str(work / f"jobserver-{index}")
        os.mkfifo(jobserver, 0o600)
        os.open(jobserver, os.O_RDWR)
        process = start(adapter, work, jobserver, block_seconds=block_seconds)
        marker = Path(f"{jobserver}.waiting")
        if not wait_for(marker.exists):
            msg = f"build {index} never reached its pre-spawn wait: {refusal(process)}"
            raise RecoveryError(msg)
        _release_slot(jobserver)
        compiler = Path(f"{jobserver}.compiler")
        if not wait_for(compiler.exists):
            msg = (
                f"build {index} never started its visible compiler: {refusal(process)}"
            )
            raise RecoveryError(msg)
        stop(process)


def await_detached(builds: int) -> dict[str, object]:
    """Wait for the killed builds to hold every token without visible work.

    Parameters
    ----------
    builds : int
        The number of killed builds whose work the cache must still hold.

    Returns
    -------
    dict[str, object]
        The status document proving the retained work, which carries the
        supervisor's own observation of compiler roots.

    Raises
    ------
    RecoveryError
        If the whole pool is never retained. Every claim either exercise makes
        afterwards is about a starved pool — all ``builds`` tokens held, all of
        them waiting on the cache's accounting, and the drain probe calling the
        cause live cache work — so a partial reading is waited out rather than
        reported.
    """
    if not wait_for(lambda: _fully_detached(builds)):
        msg = f"the whole pool was never retained by killed builds: {status()}"
        raise RecoveryError(msg)
    return status()


def _fully_detached(builds: int) -> bool:
    """Answer whether one document shows the whole pool retained.

    Returns
    -------
    bool
        Whether the drain fault names live cache work, every token is held,
        and every one of them waits on the server's accounting. All three are
        read from a single document, so the answer describes one instant; a
        supervisor that has not finished reaping the killed builds yet answers
        False rather than showing a half-retained pool.
    """
    document = status()
    return (
        retained(document)
        and document["held"] == builds
        and len(draining(document)) == builds
    )


def await_queued(waiting: subprocess.Popen[bytes]) -> None:
    """Require the build behind the retained tokens to be waiting, not admitted.

    Parameters
    ----------
    waiting : subprocess.Popen[bytes]
        The extra build, which must not have been admitted.

    Raises
    ------
    RecoveryError
        If the build is admitted, or has already ended. A build that ended is
        explained by its own adapter output, since the only way it can end
        without a token is a refusal.
    """
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        # Both facts are read as close together as the interfaces allow: the
        # queue is the supervisor's, the liveness is this process's. Neither
        # can change before recovery, because only a released token can admit
        # the build, so a reading that disagrees is simply retried.
        queued = status()["queued"]
        if queued and waiting.poll() is None:
            return
        if waiting.poll() is not None:
            break
        time.sleep(0.05)
    msg = (
        f"the extra build was admitted or ended before recovery: "
        f"{refusal(waiting)}, queued={status()['queued']}"
    )
    raise RecoveryError(msg)


def lower_soft_limit() -> None:
    """Stop this fixture from exceeding the supervisor's own hard limit.

    ``attributes.plan_limit`` refuses a caller whose soft open-file limit is
    above the reachable hard limit, and the scenario pins the supervisor at
    65536 while a container inherits 524288. Every other adapter invocation in
    this scenario lowers its own soft limit first; these fixtures do the same,
    so an exercise cannot fail for a reason that has nothing to do with
    retained work.
    """
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    ceiling = (
        _SOFT_DESCRIPTOR_LIMIT
        if hard == resource.RLIM_INFINITY
        else min(_SOFT_DESCRIPTOR_LIMIT, hard)
    )
    if soft == resource.RLIM_INFINITY or soft > ceiling:
        resource.setrlimit(resource.RLIMIT_NOFILE, (ceiling, hard))
