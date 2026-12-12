"""Contracts that keep the Makefile asking for every version banner it prints.

The gate's evidence claims to describe the commands that actually run, and the
probe can only substantiate that for the programs it is told to interrogate.
Each ``--execute`` the recipe passes is one banner; a program dropped from that
list is not a smaller report but a silent gap, because the record it produces
looks complete while one command in the set carries no version at all.

The probes are not the only writers. ``verify`` emits the lock verdicts that
make a local run's journal answer "which committed resolution produced these
versions", and the summary is what renders the journal for a reader. A verb
that cannot reach the journal is not a smaller report either: the fingerprint
is still printed to the log, so the omission only shows up as a summary missing
the section it was supposed to add.

The probe's own half of the contract lives beside the module that implements
it, in ``scripts/tests/test_molecule_toolchain_versions.py``, which pins that a
named program is launched rather than merely resolved. This module reads the
Makefile as text and holds the other half: which programs each probe is asked
about, that the request survives argparse's separator, and that every verb
which can journal knows where the journal is. The two halves are deliberately
apart, since one is a property of the recipe and the other of the reader, and
neither can be inferred from the other.

See docs/developers-guide.md, "The Molecule toolchain".
"""

from __future__ import annotations

import typing as typ

import pytest
from coderabbit_cli_test_utils import MAKEFILE, extract_make_target

TOOLCHAIN_TARGET: typ.Final = "molecule-toolchain"
# The variable every journaling verb reads to find the journal, and the
# variable the summary reads and writes. Both are `?=` in the Makefile with a
# non-empty default, so a recipe that omits the prefix at one verb does not
# disable journalling — it splits it, leaving that verb's record out of a
# journal the other verbs are still writing.
JOURNAL_VARIABLE: typ.Final = "MOLECULE_TOOLCHAIN_REPORT"
SUMMARY_VARIABLE: typ.Final = "MOLECULE_TOOLCHAIN_SUMMARY"
# The programs each probe must interrogate, spelled here rather than read from
# the recipe so that dropping one is a failure rather than a consistently
# smaller expectation. Each entry names a command that runs in that
# environment, which is what makes its version the reader's business:
#
# - ``molecule`` and ``pytest`` drive the two suites.
# - both probes name ``ansible-playbook`` and ``ansible-galaxy`` because both
#   environments use them: the scenario provisioner runs the first and
#   ``molecule-dependencies`` installs with the second, while the BDD suite
#   shells out to both.
# - the scenario probe names ``$(MOLECULE_DRIVER)`` rather than a driver,
#   because the OCI client is the one program in the set that a variable
#   selects; a literal here would interrogate a client the run may not use.
EXPECTED_PROGRAMS: typ.Final[dict[str, tuple[str, ...]]] = {
    "molecule": (
        "molecule",
        "ansible-galaxy",
        "ansible-playbook",
        "$(MOLECULE_DRIVER)",
    ),
    "bdd": ("pytest", "ansible-playbook", "ansible-galaxy"),
}
# The command each probe runs for its own banner, after argparse's ``--``.
# This is the strongest reading available because it cannot drift from the
# command itself, so each probe names one rather than relying on the program
# list alone.
EXPECTED_COMMANDS: typ.Final[dict[str, str]] = {
    "molecule": "molecule --version",
    "bdd": "ansible-playbook --version",
}


def _logical_lines(recipe: str) -> list[str]:
    """Return the recipe's commands, with backslash continuations joined.

    Returns
    -------
    list[str]
        One entry per command the shell would run, so a flag sitting on a
        continued line is read as part of the command that carries it rather
        than as a fragment that happens to hold it.
    """
    joined: list[str] = []
    buffer: list[str] = []
    for raw_line in recipe.splitlines():
        stripped = raw_line.strip()
        if stripped.endswith("\\"):
            buffer.append(stripped[:-1].strip())
            continue
        buffer.append(stripped)
        joined.append(" ".join(part for part in buffer if part))
        buffer = []
    return [line for line in joined if line]


def _probe_invocations() -> dict[str, str]:
    """Return each probe command the toolchain target runs, keyed by its label.

    Returns
    -------
    dict[str, str]
        The joined command line for every ``probe --label <name>`` the recipe
        contains.
    """
    recipe = extract_make_target(MAKEFILE.read_text(encoding="utf-8"), TOOLCHAIN_TARGET)
    invocations: dict[str, str] = {}
    for line in _logical_lines(recipe):
        marker = "probe --label "
        if marker not in line:
            continue
        label = line.split(marker, maxsplit=1)[1].split()[0]
        invocations[label] = line
    return invocations


@pytest.mark.parametrize("label", sorted(EXPECTED_PROGRAMS))
def test_each_probe_interrogates_every_program_in_its_set(label: str) -> None:
    """A probe is asked about each command whose version it is trusted to report.

    The missing half is what makes this worth a contract: a probe that resolves
    a program but never runs it reports a path and no version, and a record
    with a gap in it reads exactly like a complete one. Each flag must also
    precede the ``--`` separator, because argparse reads everything after it as
    the command to run rather than as a program to query.
    """
    invocations = _probe_invocations()
    assert label in invocations, (
        f"{TOOLCHAIN_TARGET} must probe the {label} environment; "
        f"it probes {sorted(invocations)}"
    )
    invocation = invocations[label]
    separator = invocation.find(" -- ")

    assert separator != -1, (
        f"the {label} probe must name the command it runs for its own banner "
        f"after `--`; its invocation is:\n{invocation}"
    )
    for program in EXPECTED_PROGRAMS[label]:
        flag = f"--execute {program}"
        assert flag in invocation, (
            f"the {label} probe must be asked to interrogate {program!r}, or "
            f"its version is reported as a path with no banner; missing from:"
            f"\n{invocation}"
        )
        assert invocation.index(flag) < separator, (
            f"{flag!r} must precede the `--` separator in the {label} probe. "
            "Everything after it is the command to run, so the flag would "
            f"become an argument to that command instead:\n{invocation}"
        )


def test_the_scenario_probe_interrogates_the_selected_driver() -> None:
    """The driver program is named by variable, so the banner matches the run.

    The extra is selected from ``MOLECULE_DRIVER`` and the guard refuses a
    driver outside the declared pair, so a literal program here would be the
    one place the two could disagree: a Docker run would report the Podman
    client's version as the client its scenarios used.
    """
    invocation = _probe_invocations()["molecule"]

    assert "--execute $(MOLECULE_DRIVER)" in invocation, (
        "the scenario probe must interrogate the driver variable rather than a "
        f"literal client, or a non-default driver reports the wrong version:"
        f"\n{invocation}"
    )


@pytest.mark.parametrize("label", sorted(EXPECTED_COMMANDS))
def test_each_probe_runs_a_command_for_its_own_banner(label: str) -> None:
    """Each probe runs one of the commands it describes, for its own output.

    A record built only from ``--version`` interrogations would be a set of
    readings the probe took on the run's behalf. Running a program the gate
    itself launches is stronger, because the banner then cannot drift from the
    command that produces it, so neither probe may be reduced to the flags.
    """
    invocation = _probe_invocations()[label]

    assert invocation.endswith(f"-- {EXPECTED_COMMANDS[label]}"), (
        f"the {label} probe must run {EXPECTED_COMMANDS[label]!r} for its own "
        f"version output; its invocation ends:\n{invocation}"
    )


def test_every_journaling_verb_is_told_where_the_journal_is() -> None:
    """Each verb that writes a record is handed the journal's path.

    `emit` reads the destination from the environment and drops the record when
    it is unset, so the prefix on the command is what decides whether a verb
    contributes. Both `?=` defaults are non-empty, so omitting the prefix does
    not disable journalling — it silently splits it, leaving a journal the
    probes are still appending to while the lock verdicts go only to the log.
    A local run then renders a summary with no freshness section at all, which
    reads as a lock that had nothing to say rather than one never asked.
    """
    recipe = extract_make_target(MAKEFILE.read_text(encoding="utf-8"), TOOLCHAIN_TARGET)
    prefix = f'{JOURNAL_VARIABLE}="$({JOURNAL_VARIABLE})"'
    journaling = [
        line
        for line in _logical_lines(recipe)
        if "molecule_toolchain_report.py" in line
    ]

    assert journaling, f"{TOOLCHAIN_TARGET} must run the reporter at all"
    for line in journaling:
        if " summary" in line:
            continue
        assert prefix in line, (
            f"every verb that writes a record must be given the journal's path, "
            f"or its record is dropped and only the log keeps it; {prefix!r} is "
            f"missing from:\n{line}"
        )


def test_the_summary_reads_the_journal_the_verbs_were_given() -> None:
    """The summary is handed the same journal the writing verbs were.

    A reader of the summary is reading the journal rendered, so the two paths
    must be the same variable rather than the same default: pointing the
    summary at a literal would break the override that sends both to a CI
    run's retained directory.
    """
    recipe = extract_make_target(MAKEFILE.read_text(encoding="utf-8"), TOOLCHAIN_TARGET)
    summaries = [line for line in _logical_lines(recipe) if " summary" in line]

    assert summaries, f"{TOOLCHAIN_TARGET} must render a summary"
    for line in summaries:
        for variable in (JOURNAL_VARIABLE, SUMMARY_VARIABLE):
            assert f'{variable}="$({variable})"' in line, (
                f"the summary must read {variable} from the environment the "
                f"writing verbs were given, not from a literal; missing "
                f"from:\n{line}"
            )
