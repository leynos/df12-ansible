"""Render read-only ``systemctl`` and ``journalctl`` doubles for tests.

Guildmaster tests need a service and a journal they can script without
touching the developer's own. A double records every argument it receives and
answers from a sequence that repeats its last entry, so a test can vary the
evidence between retries. Anything that is not a query is refused, which makes
a mutation attempt fail loudly instead of quietly reaching a real service.

Examples
--------
>>> answers = Answers(shows=("ActiveState=active",))
>>> answers.journals
{}
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed test argv uses no shell.
import sys
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

# Stands in for the unit's MainPID in scripted `systemctl show` answers until
# a case knows which process it started or reaped.
MAIN_PID = "@MAIN_PID@"

# A stand-in that somehow escapes its scope would only idle, but the bound
# keeps a crashed run from leaving one behind for long.
_DAEMON_LIFETIME_SECONDS = 120


class _StandIns:
    """The stand-in processes one :func:`stand_in_daemons` scope owns."""

    def __init__(self) -> None:
        """Start with no processes and an empty cleanup stack."""
        self._stack = contextlib.ExitStack()
        self._processes: list[subprocess.Popen[bytes]] = []

    def spawn(self, argv: tuple[str, ...]) -> int:
        """Start one idle stand-in and return its process identifier.

        Returns
        -------
        int
            The identifier of the process this scope now owns.
        """
        # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell.
        process = self._stack.enter_context(
            subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    f"import time; time.sleep({_DAEMON_LIFETIME_SECONDS})",
                    *argv,
                ],
            )
        )
        self._processes.append(process)
        return process.pid

    def close(self) -> None:
        """Kill every owned stand-in, then wait for each to exit."""
        for process in self._processes:
            process.kill()
        self._stack.close()


# The open `stand_in_daemons` scopes, innermost last.
_SCOPES: list[_StandIns] = []


@contextlib.contextmanager
def stand_in_daemons() -> cabc.Iterator[None]:
    """Own the stand-in processes started inside the block.

    On exit, including after a failed assertion, every stand-in started in
    the block is killed and reaped, so none outlives the test that needed it.

    Yields
    ------
    None
        Control to the block that starts stand-ins with :func:`spawn_daemon`.

    Examples
    --------
    >>> with stand_in_daemons():
    ...     pid = spawn_daemon(("--tokens=4",))
    """
    scope = _StandIns()
    _SCOPES.append(scope)
    try:
        yield
    finally:
        _SCOPES.pop()
        scope.close()


def spawn_daemon(argv: tuple[str, ...]) -> int:
    """Start an idle process whose argument vector the verifier can read.

    The verifier reads ``/proc/<MainPID>/cmdline``, so a fixture needs a real
    process rather than a scripted answer. The process does nothing but wait,
    and the innermost :func:`stand_in_daemons` scope stops and reaps it.

    Parameters
    ----------
    argv : tuple[str, ...]
        Arguments appended after the interpreter and its idle script, standing
        in for the options the real daemon was started with.

    Returns
    -------
    int
        The process identifier to report as the unit's ``MainPID``.

    Raises
    ------
    RuntimeError
        If no :func:`stand_in_daemons` scope is open to own the process.
    """
    if not _SCOPES:
        msg = "spawn_daemon needs an enclosing stand_in_daemons() scope to reap it"
        raise RuntimeError(msg)
    return _SCOPES[-1].spawn(argv)


def vacant_pid() -> int:
    """Return the identifier of a process that has already exited.

    Returns
    -------
    int
        A process identifier with no ``/proc`` entry at the time of the call.
    """
    with subprocess.Popen([sys.executable, "-c", "pass"]) as process:
        process.wait()
        return process.pid


_SCRIPT = '''#!__PYTHON__
import json
import pathlib
import sys

state_path = pathlib.Path(__STATE__)
answers = json.loads(__ANSWERS__)
state = json.loads(state_path.read_text()) if state_path.exists() else {}
command = pathlib.Path(sys.argv[0]).name
arguments = sys.argv[1:]
with pathlib.Path(__LOG__).open("a", encoding="utf-8") as stream:
    stream.write(json.dumps([command, *arguments]) + "\\n")


def take(sequence, key, default):
    """Return the next scripted answer for one key, repeating the last."""
    if not sequence:
        return default
    index = min(state.get(key, 0), len(sequence) - 1)
    state[key] = state.get(key, 0) + 1
    return sequence[index]


if command == "journalctl":
    filters = [item for item in arguments if item.startswith("_SYSTEMD_INVOCATION_ID=")]
    if "--system" not in arguments or len(filters) != 1:
        sys.exit("refuses an unexpected journal query: " + repr(arguments))
    invocation = filters[0].partition("=")[2]
    answers_for_invocation = answers["journals"].get(invocation, [""])
    text = take(answers_for_invocation, "journal:" + invocation, "")
    rc = take(answers["journal_rcs"], "journal-rc", 0)
    if rc:
        sys.stderr.write("scripted journal failure\\n")
    sys.stdout.write(text)
    state_path.write_text(json.dumps(state))
    sys.exit(rc)

if arguments[:1] == ["is-enabled"] and answers["unit_file_state"]:
    state_name = answers["unit_file_state"]
    sys.stdout.write(state_name + "\\n")
    state_path.write_text(json.dumps(state))
    sys.exit(0 if state_name == "enabled" else 1)

if arguments[:1] != ["show"]:
    sys.exit("refuses a service mutation: " + repr(arguments))
text = take(answers["shows"], "show", "")
rc = take(answers["show_rcs"], "show-rc", 0)
if rc:
    sys.stderr.write("scripted unit query failure\\n")
sys.stdout.write(text)
state_path.write_text(json.dumps(state))
sys.exit(rc)
'''


@dataclasses.dataclass(frozen=True, slots=True)
class Answers:
    """Scripted answers for one pair of command doubles.

    Parameters
    ----------
    shows : tuple[str, ...]
        ``systemctl show`` answers in call order; the last entry repeats.
    journals : dict[str, tuple[str, ...]]
        Journal answers keyed by invocation ID, in call order; the last entry
        for an invocation repeats. An unlisted invocation reads as empty.
    show_rcs : tuple[int, ...]
        Return codes for successive ``show`` calls, repeating the last. An
        empty tuple means every call succeeds.
    journal_rcs : tuple[int, ...]
        Return codes for successive journal calls, repeating the last.
    unit_file_state : str
        When non-empty, ``is-enabled`` reports it and exits 0 for ``enabled``
        and 1 otherwise. When empty, ``is-enabled`` is refused.
    """

    shows: tuple[str, ...] = ("",)
    journals: dict[str, tuple[str, ...]] = dataclasses.field(default_factory=dict)
    show_rcs: tuple[int, ...] = ()
    journal_rcs: tuple[int, ...] = ()
    unit_file_state: str = ""


def install(bin_dir: pathlib.Path, answers: Answers, command_log: pathlib.Path) -> None:
    """Write executable ``systemctl`` and ``journalctl`` doubles.

    Parameters
    ----------
    bin_dir : pathlib.Path
        Existing directory that receives the two executables and their
        recorded call counters.
    answers : Answers
        The scripted answers both doubles share.
    command_log : pathlib.Path
        JSON-lines file receiving one entry per command the doubles receive.
        It is created on the first call.
    """
    config = json.dumps({
        "shows": list(answers.shows),
        "journals": {key: list(value) for key, value in answers.journals.items()},
        "show_rcs": list(answers.show_rcs),
        "journal_rcs": list(answers.journal_rcs),
        "unit_file_state": answers.unit_file_state,
    })
    script = (
        _SCRIPT
        .replace("__PYTHON__", sys.executable)
        .replace("__STATE__", repr(str(bin_dir / "double-state.json")))
        .replace("__ANSWERS__", repr(config))
        .replace("__LOG__", repr(str(command_log)))
    )
    for name in ("systemctl", "journalctl"):
        executable = bin_dir / name
        executable.write_text(script, encoding="utf-8")
        executable.chmod(0o755)


def commands(command_log: pathlib.Path) -> list[list[str]]:
    """Read the recorded commands in call order.

    Parameters
    ----------
    command_log : pathlib.Path
        JSON-lines file written by the doubles.

    Returns
    -------
    list[list[str]]
        Each command's executable name followed by its arguments.
    """
    if not command_log.exists():
        return []
    return [
        typ.cast("list[str]", json.loads(line))
        for line in command_log.read_text(encoding="utf-8").splitlines()
    ]
