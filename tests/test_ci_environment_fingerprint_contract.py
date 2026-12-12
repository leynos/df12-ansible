"""The fingerprint's facts must have a source in the lane that publishes them.

``scripts/ci_environment_fingerprint.py`` declares a fixed set of facts and
reports one it cannot read as ``unavailable``. That is the right answer for a
fact the platform genuinely does not supply, and the wrong one for a fact the
scenario lane was supposed to set: the field ships, a comparison reads it, and
it says nothing at all.

Nothing in the script's own suite can catch that. A unit test supplies the
variable itself -- the fingerprint's tests hold a fixture that lists values for
the whole allowlist -- so the suite passes whether or not any workflow ever
sets them. The disagreement is between two files, and only a check that reads
both can see it. That is what this module is.

It reads them from opposite directions on purpose. The variables come from the
script's own source, by parsing its environment reads, rather than from a list
restated in the test tree: two copies of a name list agree with each other
whether or not either agrees with the code that runs, so a contract comparing
them asserts nothing about production. The declarations come from the parsed
workflow, through the same reader the other CI contracts use.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

from ci_profiling_sources import (
    RUNNER_PROVIDED_PREFIXES,
    environment_variables_read,
)
from ci_profiling_workflow import (
    MOLECULE_COORDINATE,
    reporting_step_environment,
)


def test_the_script_reads_something() -> None:
    """The reader must find the script's environment reads at all.

    Every assertion below is a comparison against what
    :func:`environment_variables_read` returns, so an empty result would make
    them all pass while asking nothing. An empty result has two causes worth
    telling apart from a passing lane: the script stopped reading the
    environment, or it still does and the reader no longer recognizes how.
    """
    read = environment_variables_read()

    assert read, (
        "no environment variables were read from the fingerprint script, so "
        "the contract over them would pass vacuously; either the script "
        "stopped reading the environment or its reader needs updating"
    )


def test_the_lane_supplies_every_variable_the_fingerprint_reads() -> None:
    """A field the fingerprint reads must have a source the lane declares.

    Read against the script's own ``_environment`` calls rather than against a
    list restated here, so this asks what the fingerprint reads rather than
    whether two copies of the same names agree.
    """
    must_be_declared = {
        name
        for name in environment_variables_read()
        if not name.startswith(RUNNER_PROVIDED_PREFIXES)
    }
    supplied = reporting_step_environment()
    unset = sorted(must_be_declared - supplied.keys())

    assert not unset, (
        f"{MOLECULE_COORDINATE[0]} must supply {unset} to the reporting step, "
        "or the fingerprint publishes `unavailable` for facts it was meant to "
        "carry. The runner supplies the "
        f"{list(RUNNER_PROVIDED_PREFIXES)} families itself; everything else "
        "has to be declared."
    )
