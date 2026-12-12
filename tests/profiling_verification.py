"""What a real profiling run must leave behind, as ordinary Python.

The behavioural suite for the Molecule task-profile seam drives a real
Molecule invocation and then reads its transcript. Keeping the readings here,
apart from the pytest module that owns the fixture and the subprocess, gives
the checks names and messages of their own: a failure says which reading of
the transcript disagreed rather than only that an assertion inside a test
body was false. This module is not a test module, so its ``assert``
statements carry the repository's inline annotation. See
``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

import pathlib
import re
import sys
import typing as typ

# The parser is a script rather than an installed package, so this module
# reaches it the same way its test modules do. The insert is idempotent and
# happens at import time so every caller sees one import path.
_SCRIPTS_DIRECTORY = pathlib.Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIRECTORY))

from molecule_profile_parser import (  # ruff: ignore[module-import-not-at-top-of-file] - path set above.
    parse_scenario_log,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from molecule_profile_parser import ScenarioProfile

__all__ = [
    "assert_actions_are_clocked",
    "assert_callback_enabled",
    "assert_cleanup_still_ran",
    "assert_failure_is_visible",
    "assert_incomplete_run_is_marked",
    "callback_names",
    "failed_return_code",
    "transcript_path",
]

PROFILE_CALLBACK: typ.Final = "ansible.posix.profile_tasks"
# ``ansible-config dump`` reports the resolved callback list as one line per
# setting, with the source it came from in parentheses:
# ``CALLBACKS_ENABLED(/path/ansible.cfg) = ['ansible.posix.profile_tasks']``.
# The list is Python-repr shaped because that is how the dump renders a list
# value, so the names are read out of it rather than split on commas.
CALLBACKS_ENABLED_LINE: typ.Final = re.compile(
    r"^CALLBACKS_ENABLED\([^)]*\)\s*=\s*(?P<names>\[.*\])\s*$", re.MULTILINE
)
QUOTED_NAME: typ.Final = re.compile(r"['\"](?P<name>[^'\"]+)['\"]")
# Molecule reports an action's end as ``Executed: <outcome>``; a failure adds
# the cause in parentheses after the outcome word.
FAILED_OUTCOME: typ.Final = "Executed: Failed"
# Ansible's own report of the code it ended with, which Molecule passes through
# on the line after the failure. This is the one return code present in both
# renderings: with markup on, Molecule also draws a `Return code:` footer, but
# ``AnsiOutput.finalize`` returns early when markup is off, so a piped CI job
# retains the Ansible line and no footer at all.
ANSIBLE_RETURN_CODE: typ.Final = re.compile(r"Ansible return code was (?P<code>\d+)")
# The action Molecule names when a run's teardown happens in a second
# invocation. A scenario target that passes ``--destroy=never`` leaves cleanup
# to the scheduler, which runs the matching ``molecule-cleanup-*`` target; that
# invocation therefore opens with the destroy sequence rather than continuing
# the first run's.
DESTROY_ACTION: typ.Final = "destroy"
# Molecule's border, as ``molecule.ansi_output`` draws it: an indent, the box
# vertical and one space. Readings that look for a literal line must accept a
# developer's boxed transcript as well as the plain one CI retains.
BORDER_PREFIX: typ.Final = re.compile(r"^\s*│ ?")


def _unbordered(stdout: str) -> str:
    """Return a transcript with Molecule's border prefix removed per line.

    Molecule boxes its child output when it decides to render markup, which it
    does for a developer's terminal and never for a piped CI job. Both shapes
    carry the same text, so removing the border makes a reading independent of
    which one the run produced. Wrapped continuations are not rejoined, so
    readings that depend on a line's full text do not rely on it.

    Parameters
    ----------
    stdout
        The Molecule transcript, with control sequences already removed.

    Returns
    -------
    str
        The transcript with every border prefix stripped.
    """
    return "\n".join(BORDER_PREFIX.sub("", line) for line in stdout.splitlines())


def callback_names(configuration_dump: str, generated_config: str) -> tuple[str, ...]:
    """Return the enabled callback plugin names the run reports.

    The names come from two independent places on purpose: ``ansible-config
    dump`` reports what Ansible resolved after reading every configuration
    source, while the generated ``ansible.cfg`` records what Molecule asked
    for. A run where only one of them names the callback has not enabled it
    for the playbooks it ran.

    Parameters
    ----------
    configuration_dump
        Output of ``ansible-config dump --only-changed``.
    generated_config
        Contents of the ``ansible.cfg`` Molecule generated.

    Returns
    -------
    tuple[str, ...]
        Enabled callback names, sorted, present in both sources.
    """
    from_dump: set[str] = set()
    for match in CALLBACKS_ENABLED_LINE.finditer(configuration_dump):
        from_dump.update(
            name.group("name") for name in QUOTED_NAME.finditer(match.group("names"))
        )
    declared = {
        name.strip()
        for line in generated_config.splitlines()
        if line.startswith("callbacks_enabled")
        for name in line.partition("=")[2].split(",")
        if name.strip()
    }
    return tuple(sorted(from_dump & declared))


def assert_callback_enabled(names: cabc.Sequence[str]) -> None:
    """Assert the profile_tasks callback is among the enabled callbacks.

    Parameters
    ----------
    names
        Enabled callback names, as :func:`callback_names` returns them.
    """
    assert PROFILE_CALLBACK in names, (  # ruff: ignore[assert] - fixture assertion
        f"the run must enable {PROFILE_CALLBACK}; the enabled callbacks were "
        f"{list(names)}"
    )


def assert_actions_are_clocked(profile: ScenarioProfile) -> None:
    """Assert every action that ran a playbook was clocked to its last task.

    A callback that loads but does not run leaves the task banners without
    their timestamp lines, so counting what was closed is what distinguishes a
    real measurement from a configuration key nobody consumed. An interrupted
    action is reported rather than forgiven: its trailing tasks have no
    duration, and a run this suite expects to complete must not have one.

    Parameters
    ----------
    profile
        The parsed reading of the run's transcript.
    """
    assert profile.actions, (  # ruff: ignore[assert] - fixture assertion
        "the transcript must name at least one action"
    )
    for action in profile.actions:
        if not action.tasks:
            # Molecule's own actions -- dependency, syntax, destroy on a
            # scenario with no playbooks -- run no playbook and so have no
            # task timings to report.
            continue
        assert action.is_complete, (  # ruff: ignore[assert] - fixture assertion
            f"{action.action} must reach the callback's task summary; the run "
            "was interrupted before its last task could be clocked"
        )
        assert not action.unmeasured_tasks, (  # ruff: ignore[assert] - fixture assertion
            f"{action.action} left {[task.name for task in action.unmeasured_tasks]} "
            "without a duration"
        )
        for task in action.tasks:
            assert task.seconds is not None, (  # ruff: ignore[assert] - fixture assertion
                f"{action.action}'s task {task.name!r} has no duration"
            )
            assert task.seconds >= 0, (  # ruff: ignore[assert] - fixture assertion
                f"{action.action}'s task {task.name!r} reported {task.seconds!r}"
            )
        assert action.elapsed_seconds is not None, (  # ruff: ignore[assert] - fixture assertion
            f"{action.action} must report its playbook's cumulative elapsed time"
        )


def assert_failure_is_visible(stdout: str) -> None:
    """Assert a failed run says so rather than passing quietly.

    Parameters
    ----------
    stdout
        The Molecule transcript of the failed run.
    """
    assert FAILED_OUTCOME in stdout, (  # ruff: ignore[assert] - fixture assertion
        "a failed playbook must be reported as a failed action"
    )
    code = failed_return_code(stdout)
    assert code is not None, (  # ruff: ignore[assert] - fixture assertion
        "the failed action must report the return code it ended with"
    )
    assert code != 0, (  # ruff: ignore[assert] - fixture assertion
        "the failed action must not be reported with a zero return code"
    )


def failed_return_code(stdout: str) -> int | None:
    """Return the return code the first failed action ended with.

    The code is read from Ansible's own ``Ansible return code was N`` line,
    which Molecule passes through when the playbook fails. Molecule's
    ``Return code: N`` footer is not usable for this: it is drawn only when
    Molecule renders markup, and a CI job's piped output is the plain shape.

    Parameters
    ----------
    stdout
        The Molecule transcript of the failed run.

    Returns
    -------
    int | None
        The return code, or ``None`` when the transcript reports no failure
        with a return code ahead of it.
    """
    index = stdout.find(FAILED_OUTCOME)
    if index < 0:
        return None
    codes = ANSIBLE_RETURN_CODE.findall(stdout[:index])
    return int(codes[-1]) if codes else None


def assert_cleanup_still_ran(stdout: str) -> None:
    """Assert the run that failed still reached its cleanup action.

    A failure that suppressed the tear-down would leave containers and
    temporary state behind, so the transcript has to show the action, not
    only the failure.

    Parameters
    ----------
    stdout
        The Molecule transcript of the failed run.
    """
    index = stdout.find(FAILED_OUTCOME)
    tail = stdout[index:] if index >= 0 else stdout
    # Molecule names the action, then reports it. The action marker is the
    # bracket or arrow form depending on whether markup was rendered, so the
    # action name is matched against the parsed transcript instead of against
    # either rendering's punctuation.
    destroy_ran = any(
        action.action == DESTROY_ACTION for action in parse_scenario_log(tail).actions
    )
    assert destroy_ran, (  # ruff: ignore[assert] - fixture assertion
        "a failed run must still execute its cleanup action"
    )


def assert_incomplete_run_is_marked(stdout: str) -> None:
    """Assert a truncated run shows no task summary.

    The truncated transcript ends mid-converge, so a reader that reported
    every task it saw as timed would be inventing the durations of the tasks
    that never ran.

    Parameters
    ----------
    stdout
        The truncated Molecule transcript.
    """
    assert "TASKS RECAP" not in stdout, (  # ruff: ignore[assert] - fixture assertion
        "this fixture is meant to end before the task summary is printed"
    )
    assert "TASK [" in _unbordered(stdout), (  # ruff: ignore[assert] - fixture assertion
        "the incomplete fixture must still show the tasks that did run"
    )


def transcript_path(log_directory: Path, target: str) -> Path:
    """Return where one scenario's transcript belongs.

    The name mirrors ``PathLogStore._path_for``, which writes
    ``<directory>/<name>.log`` for the name the scheduler bounded the
    scenario's target to. One scenario target retains one log holding every
    action it ran, so an action is found inside that log by its marker rather
    than by a file of its own.

    Returns
    -------
    Path
        The path the log store writes a scenario's output to.
    """
    return log_directory / f"{target}.log"
