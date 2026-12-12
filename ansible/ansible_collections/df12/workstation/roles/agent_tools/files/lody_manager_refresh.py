"""Restart the owner's user manager when compile admission last read quiet.

The Lody storage migration restarts ``user@<uid>.service`` so a session started
afterwards can reach the shared ``lody`` group. That restart stops every
service in the manager, compile admission included, so [ADR 011] requires the
deciding check to happen *immediately before* the stop. Two Ansible tasks are
seconds apart, and a compiler group admitted in that gap is killed by the
restart.

This command is that boundary: one process decides and then stops, with no
interpreter start, probe round trip or task dispatch between the two. It is
installed on the host and run with ``python3 -I``, so neither the caller's
``PYTHONPATH`` nor the script's own directory can stand in for its dependencies,
and it imports only the standard library.

The check is a snapshot, not a lock. ``build-limits`` offers no operation that
refuses a new admission while this process holds the decision, so a request
arriving after the probe returns is admitted and then killed by the stop. That
residue is why the probe is retaken here rather than trusted from the calling
task, and it is the whole of the guarantee available without an admission-side
pause. A quiet window therefore has to be arranged from outside the run: the
operator withholds builds, and no task in this repository claims to have done
more than observe.

The admission probe is a separate command, so a query never shares a process
with the mutation. :func:`main` spawns it through the injected runner, reads its
document, and asks the installed :mod:`admission_guard` for the verdict. The
probe's own non-zero status is a refusal too: a supervisor that could not be
reached is not a quiet pool.

Exit statuses
-------------
0
    The manager was restarted, or the host opted out of the guarded restart.
3
    Compile admission is not quiet. Nothing was restarted.
124
    The stop was still running at the bound. The systemd job continues, so the
    operator must not issue a second restart over it.

[ADR 011]: docs/adrs/adr-0011-sccache-under-compile-admission.md
"""

from __future__ import annotations

import contextlib
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed local tools and argv vectors only.
import sys
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

QUIET = 0
BUSY = 3
TIMED_OUT = 124
GUARD_ACCEPTED = 0
RESTART_TIMEOUT_SECONDS = 300
POSITIONAL_ARGUMENTS = 5


class Manager(typ.NamedTuple):
    """The identity the restart acts on.

    A ``NamedTuple`` rather than a dataclass because the tests execute this
    file from its path, and ``dataclasses`` resolves a generated class through
    ``sys.modules[cls.__module__]``, which a path-loaded module does not have.

    Attributes
    ----------
    user : str
        The owner account the admission probe runs as, because the supervisor's
        status socket is owner-only.
    runtime_dir : str
        The owner's ``XDG_RUNTIME_DIR``, which addresses that manager's bus.
    uid : str
        The owner's UID, which names ``user@<uid>.service``.
    """

    user: str
    runtime_dir: str
    uid: str

    @property
    def unit(self) -> str:
        """The user-manager unit name for this owner.

        Returns
        -------
        str
            ``user@<uid>.service``, the unit ``systemctl`` restarts.
        """
        return f"user@{self.uid}.service"


class Runner(typ.Protocol):
    """The process boundary, injectable so the decision can be tested."""

    def __call__(
        self,
        argv: cabc.Sequence[str],
        *,
        stdin: str | None = None,
        capture_stdout: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        """Run one command and return its completed process.

        Parameters
        ----------
        argv : sequence[str]
            The executable and its arguments, never a shell string.
        stdin : str | None
            Text to feed the command, used to hand the guard its document.
        capture_stdout : bool
            Whether to capture the command's output for the caller. ``False``
            lets the child inherit this process's streams, which is what makes
            ``systemctl``'s own diagnostic reach the Ansible task result.

        Returns
        -------
        subprocess.CompletedProcess[str]
            The completed process, whose status is never raised as an error.
        """


def _runner(
    argv: cabc.Sequence[str], *, stdin: str | None = None, capture_stdout: bool = True
) -> subprocess.CompletedProcess[str]:
    """Run one fixed argument vector without a shell.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The completed process, whose status is never raised as an error.
    """
    # Fixed argv vectors and no shell, so no argument is re-parsed. Every path
    # comes from the role, which installed it; the operator's own probe is the
    # only executable read from a home directory.
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - explicit argv, never a shell.
        argv,
        input=stdin,
        capture_output=capture_stdout,
        text=True,
        check=False,
    )


def probe_admission(
    manager: Manager, probe_path: str, *, runner: Runner = _runner
) -> tuple[int, str]:
    """Ask the owner's compile admission for its status document.

    Parameters
    ----------
    manager : Manager
        The owner whose supervisor is probed.
    probe_path : str
        The owner's ``build-limits-status`` executable.
    runner : Runner
        The process boundary, defaulting to :func:`subprocess.run`.

    Returns
    -------
    tuple[int, str]
        The probe's exit status and standard output. A probe that could not be
        started reports a non-zero status with empty output, which the guard
        refuses, rather than raising into the restart path.
    """
    # `env XDG_RUNTIME_DIR=...` rather than inheriting this process's
    # environment: this command runs as root, and the supervisor socket is
    # addressed by the owner's runtime directory.
    try:
        completed = runner([
            "runuser",
            "-u",
            manager.user,
            "--",
            "env",
            f"XDG_RUNTIME_DIR={manager.runtime_dir}",
            probe_path,
            "--json",
        ])
    except OSError:
        return 1, ""
    return completed.returncode, completed.stdout


def admission_is_quiet(
    manager: Manager, probe_path: str, guard_path: str, *, runner: Runner = _runner
) -> bool:
    """Return whether the owner's compile admission reports a quiet pool.

    Parameters
    ----------
    manager : Manager
        The owner whose supervisor is probed.
    probe_path : str
        The owner's ``build-limits-status`` executable.
    guard_path : str
        The installed admission guard, run as a script with ``-I`` so neither
        the import path nor site packages can replace the predicate.
    runner : Runner
        The process boundary.

    Returns
    -------
    bool
        ``True`` only when the probe succeeded *and* the installed guard
        accepted its document. Both halves matter: a probe that never reached
        the socket leaves empty output, which parses as an empty document the
        guard refuses, and the status is the only evidence the supervisor
        answered at all.
    """
    status, document = probe_admission(manager, probe_path, runner=runner)
    if status != 0:
        return False
    return guard_verdict(guard_path, document, runner=runner) == GUARD_ACCEPTED


def guard_verdict(guard_path: str, document: str, *, runner: Runner = _runner) -> int:
    """Return the installed guard's verdict for one status document.

    Parameters
    ----------
    guard_path : str
        The installed guard, which reads its document from standard input.
    document : str
        The probe's standard output, as it stands.
    runner : Runner
        The process boundary.

    Returns
    -------
    int
        The guard's exit status, or a non-zero status if it could not run. A
        missing guard therefore refuses rather than reading as quiet.

    The guard writes no diagnostic output: its exit status is the only result
    a caller reads. The streams are still inherited so a guard that could not
    start at all explains itself in the task result.
    """
    try:
        completed = runner(
            ["python3", "-I", guard_path], stdin=document, capture_stdout=False
        )
    except OSError:
        return 1
    return completed.returncode


def restart(manager: Manager, *, runner: Runner = _runner) -> int:
    """Restart the owner's user manager and report the shell status.

    Parameters
    ----------
    manager : Manager
        The owner whose manager is restarted.
    runner : Runner
        The process boundary.

    Returns
    -------
    int
        :data:`QUIET` when the restart completed, :data:`TIMED_OUT` when it was
        still running at the bound, or the ``systemctl`` status otherwise.

    Both commands inherit this process's streams. ``systemctl`` explains a
    failed restart on its own stderr -- a missing unit, a bus error, a job
    for a unit that is already stopping -- and the task result is where an
    operator looks; capturing it here would discard the only diagnostic.
    """
    try:
        completed = runner(
            [
                "timeout",
                str(RESTART_TIMEOUT_SECONDS),
                "systemctl",
                "restart",
                manager.unit,
            ],
            capture_stdout=False,
        )
    except OSError:
        return 1
    if completed.returncode == TIMED_OUT:
        report_live_job(manager, runner=runner)
    return completed.returncode


def report_live_job(manager: Manager, *, runner: Runner = _runner) -> None:
    """Report the systemd job a timed-out restart left running.

    Parameters
    ----------
    manager : Manager
        The owner whose manager is still stopping.
    runner : Runner
        The process boundary, used to show the pending job.
    """
    # A second restart issued over a live job only queues another one, and
    # `timeout` killing the client does not cancel systemd's job, so the
    # operator is told to wait and shown what is pending.
    print(
        f"{manager.unit}: restart still running after {RESTART_TIMEOUT_SECONDS}s; "
        "systemd continues the job. Do not restart it again; wait for it.",
        file=sys.stderr,
    )
    with contextlib.suppress(OSError):
        runner(
            ["systemctl", "list-jobs", "--no-pager", manager.unit],
            capture_stdout=False,
        )


def main(argv: cabc.Sequence[str], *, runner: Runner = _runner) -> int:
    """Decide, then restart, in one process.

    Parameters
    ----------
    argv : sequence[str]
        ``<probe> <guard> <user> <runtime_dir> <uid>``, plus exactly one of
        ``--gated`` or ``--ungated``. The ungated form skips the decision on a
        host that runs no compile admission.
    runner : Runner
        The process boundary.

    Returns
    -------
    int
        The exit status documented for this module.

    Examples
    --------
    An opted-out host skips the probe entirely and only restarts:

    >>> calls = []
    >>> def fake(argv, *, stdin=None, capture_stdout=True):
    ...     calls.append(list(argv))
    ...     return subprocess.CompletedProcess(argv, 0, "", "")
    >>> main(["--ungated", "/p", "/g", "owner", "/run/user/1000", "1000"],
    ...      runner=fake)
    0
    >>> calls[0][:4]
    ['timeout', '300', 'systemctl', 'restart']
    """
    arguments, is_gated = parse(argv)
    probe_path, guard_path, user, runtime_dir, uid = arguments
    manager = Manager(user=user, runtime_dir=runtime_dir, uid=uid)
    if is_gated and not admission_is_quiet(
        manager, probe_path, guard_path, runner=runner
    ):
        return BUSY
    return restart(manager, runner=runner)


def parse(argv: cabc.Sequence[str]) -> tuple[tuple[str, ...], bool]:
    """Return the positional arguments and whether the guard is armed.

    The gate is a required choice rather than a default. A template that
    rendered an empty string would otherwise be dropped into the positional
    list, the arguments would still number five, and the restart would silently
    take one branch or the other on a host where the operator chose the
    opposite.

    Parameters
    ----------
    argv : sequence[str]
        The command line, minus the program name.

    Returns
    -------
    tuple[tuple[str, ...], bool]
        The five positional arguments, and whether ``--gated`` was given.

    Raises
    ------
    SystemExit
        If the five positional arguments are not accompanied by exactly one of
        ``--gated`` or ``--ungated``.
    """
    values = list(argv)
    gate_flags = [value for value in values if value in {"--gated", "--ungated"}]
    positional = tuple(
        value for value in values if value not in {"--gated", "--ungated"}
    )
    if len(positional) != POSITIONAL_ARGUMENTS or gate_flags not in (
        ["--gated"],
        ["--ungated"],
    ):
        msg = (
            "usage: lody_manager_refresh.py (--gated|--ungated) "
            "<probe> <guard> <user> <runtime_dir> <uid>"
        )
        raise SystemExit(msg)
    return positional, gate_flags == ["--gated"]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
