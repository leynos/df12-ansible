"""Behavioural contract for the Molecule lane's cache-outcome labels.

The `Record cache observations` step in `molecule.yml` renders one line per
cache owner from the ``actions/cache/restore`` outputs. Which line a reader
gets decides what they conclude about a run, so the label is a claim about
what happened and has to be true of the case it is printed for.

Set-ness cannot express that claim. The step's ``env:`` block declares both
outputs, so an output the action never set arrives as an empty string rather
than as an unset variable, and ``${VAR-default}`` therefore never substitutes.
The pinned action's own source fixes the matrix this step has to read:

- an exact primary-key match sets ``cache-hit`` to the literal ``true``;
- a match on a ``restore-keys`` prefix sets it to the literal ``false`` and
  sets ``cache-matched-key`` to the key it landed on; and
- a full miss returns before setting either output, and the shipped action
  carries a comment saying that is deliberate
  (``actions/cache`` issue 1466).

So the honest reading is from the pair: a true hit is an exact hit, a non-true
hit with a matched key is a partial miss, and a non-true hit with no matched
key is a miss. The step's own result decides the two remaining labels:
``failure`` for a restore step that ran and failed, whose outputs are as empty
as a miss's, and ``unset`` for one that did not run at all. Both are read from
``steps.<id>.outcome`` rather than from an output's emptiness.

These tests execute the step's own ``run`` body under Bash with the outputs
the action produces, instead of asserting on its text. A textual assertion
would pass against any script that merely contains the right words; running
the script is what proves the rendered label.

See docs/developers-guide.md, "Cache ownership".
"""

from __future__ import annotations

import dataclasses as dc
import os
import subprocess
import typing as typ
from pathlib import Path

import pytest
from ci_workflow_reader import repository_documents
from ci_workflow_step_utils import declared_step

MOLECULE_COORDINATE: typ.Final = ("molecule.yml", "rocky10-podman")
OBSERVATION_STEP: typ.Final = "Record cache observations"

# The two cache owners the step renders, named by the prefix of the summary
# line each writes and the run-outcome variable each arm labels.
CACHE_OWNERS: typ.Final = (
    ("- ansible tooling restore:", "ANSIBLE_TOOLS"),
    ("- gate uv store restore:", "GATE_UV"),
)

# A matched key as the action reports it: the full primary key or prefix-match
# key, whose trailing digest is the only part that changes between two
# generations of the same prefix.
MATCHED_KEY: typ.Final = (
    "ansible-tools-v1-Linux-X64-self-hosted-py3.12-"
    "c99b3d757d646970aad42fd89f047da2dfcb6cce703bc8128b567dbabf88143a"
)
MATCHED_GENERATION: typ.Final = MATCHED_KEY.rsplit("-", 1)[-1]


@dc.dataclass(frozen=True, slots=True)
class RestoreOutcome:
    """One `actions/cache/restore` result, as the pinned action produces it.

    Attributes
    ----------
    hit
        The step's ``cache-hit`` output. The literal ``"true"`` on an exact
        primary-key match, the literal ``"false"`` on a prefix match, and
        ``""`` on a full miss, where the action sets no output at all.
    matched
        The step's ``cache-matched-key`` output. The restored key on a match of
        either kind, and ``""`` on a full miss.
    outcome
        The restore step's own ``steps.<id>.outcome``: ``success`` when it ran
        and finished, ``failure`` when it ran and failed, and ``skipped`` when
        its ``if`` kept it from running. It is the only signal that separates
        "ran and missed" from "failed" and from "did not run", because the
        outputs are empty in all three.
    expected
        The label the summary must print for this outcome.
    """

    hit: str
    matched: str
    outcome: str
    expected: str

    @property
    def expected_generation(self) -> str:
        """The generation the summary must name for this outcome."""
        return MATCHED_GENERATION if self.matched else "none"


RESTORE_OUTCOMES: typ.Final = (
    RestoreOutcome("true", MATCHED_KEY, outcome="success", expected="exact hit"),
    RestoreOutcome("false", MATCHED_KEY, outcome="success", expected="partial miss"),
    RestoreOutcome("", "", outcome="success", expected="miss"),
    RestoreOutcome("", "", outcome="failure", expected="failure"),
    RestoreOutcome("", "", outcome="skipped", expected="unset"),
)


def _render_summary(
    tmp_path: Path, run_body: str, outcome: RestoreOutcome
) -> list[str]:
    """Run the observation step's own body and return its restore lines.

    The step is executed rather than inspected: the label is what the script
    prints, so only running it shows what a reader would see. Both owners are
    given the same outcome, because the two lines are rendered by one function
    and differ only in the variable they read.

    Parameters
    ----------
    tmp_path:
        Scratch directory standing in for the runner's working tree.
    run_body:
        The step's own ``run`` text.
    outcome:
        The restore result to present to the step.

    Returns
    -------
    list[str]
        The rendered restore lines, in the order the step writes them.
    """
    summary = tmp_path / "summary.md"
    env = os.environ.copy()
    # The workflow declares these in the step's `env:`, so every one of them is
    # set — including the outputs a full miss leaves unwritten.
    for _, prefix in CACHE_OWNERS:
        env[f"{prefix}_CACHE_HIT"] = outcome.hit
        env[f"{prefix}_MATCHED"] = outcome.matched
        env[f"{prefix}_OUTCOME"] = outcome.outcome
    env.update(
        GITHUB_STEP_SUMMARY=str(summary),
        TOOLCHAIN_SUMMARY=str(tmp_path / "absent.md"),
        JOB_STARTED_AT="",
        SETUP_STARTED="",
        SETUP_FINISHED="",
        GATE_STARTED="",
        GATE_FINISHED="",
    )
    # A fixed interpreter running the step's own body, with no argument taken
    # from a caller, so there is no command injection surface to shell out of.
    completed = subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", run_body],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, (
        "the observation step must render its summary without failing; "
        f"exited {completed.returncode}: {completed.stderr.strip()}"
    )
    return [
        line
        for line in summary.read_text(encoding="utf-8").splitlines()
        if "restore:" in line
    ]


@pytest.fixture(scope="module")
def observation_run_body() -> str:
    """Return the observation step's ``run`` text, refusing an unmodelled step."""
    step = declared_step(OBSERVATION_STEP, MOLECULE_COORDINATE, repository_documents())
    run = step.get("run")
    assert isinstance(run, str) and run.strip(), (
        f"{OBSERVATION_STEP!r} must be a run step with a body"
    )
    assert "${{" not in run, (
        "the run body must read its inputs through env, not by evaluating a "
        "workflow expression the shell cannot resolve"
    )
    return run


@pytest.mark.parametrize(
    "outcome",
    RESTORE_OUTCOMES,
    ids=lambda outcome: outcome.expected,
)
def test_each_restore_outcome_is_labelled_honestly(
    tmp_path: Path,
    observation_run_body: str,
    outcome: RestoreOutcome,
) -> None:
    """Every output combination the action produces maps to a true label.

    Each case is a shape the pinned action really emits, so a label that is
    only correct for one of them is wrong for the runs a reader most needs to
    interpret: the cold-store run whose restore missed entirely, and the run
    whose restore step never executed.
    """
    lines = _render_summary(tmp_path, observation_run_body, outcome)

    assert len(lines) == len(CACHE_OWNERS), (
        f"the step must render one restore line per cache owner; got {lines}"
    )
    for line, (label, _) in zip(lines, CACHE_OWNERS, strict=True):
        assert line.startswith(label), f"expected a line for {label!r}; got {line!r}"
        assert f"`{outcome.expected}`" in line, (
            f"a restore with hit={outcome.hit!r}, matched="
            f"{outcome.matched!r}, outcome={outcome.outcome!r} must read as "
            f"{outcome.expected!r}; got {line!r}"
        )
        assert f"`{outcome.expected_generation}`" in line, (
            f"the line must name generation {outcome.expected_generation!r}; "
            f"got {line!r}"
        )


def test_a_restore_that_ran_is_never_reported_as_unset(
    tmp_path: Path, observation_run_body: str
) -> None:
    """A full miss is a result, not an absence of one.

    The step's own ``env:`` block is what makes this the dangerous case: it
    always declares the hit variable, so a full miss arrives as an empty
    string. Reading emptiness as "did not run" would report every cold-store
    run as though the step had been skipped, which is exactly the run the
    summary exists to explain.
    """
    missed = next(outcome for outcome in RESTORE_OUTCOMES if outcome.expected == "miss")
    lines = _render_summary(tmp_path, observation_run_body, missed)

    for line in lines:
        assert "unset" not in line, (
            "a restore step that ran must never be reported as unset, "
            f"whatever its outputs; got {line!r}"
        )


def test_a_restore_that_did_not_run_is_reported_as_unset(
    observation_run_body: str, tmp_path: Path
) -> None:
    """The skipped case still has to be expressible.

    Reserving ``unset`` for a step that did not run only helps if the step can
    tell that case apart from a miss. It cannot do so from the outputs, which
    are empty either way, so the distinction has to come from the ``steps``
    context — and this asserts the step actually reads it.
    """
    lines = _render_summary(tmp_path, observation_run_body, RESTORE_OUTCOMES[-1])

    assert all("`unset`" in line for line in lines), (
        f"a restore step that did not run must read as unset; got {lines}"
    )


def test_a_restore_that_failed_is_not_reported_as_unset(
    observation_run_body: str, tmp_path: Path
) -> None:
    """A failed restore says so rather than claiming the step never ran.

    A restore that runs and fails leaves both outputs as empty as a miss does,
    so only the step's outcome can tell the two apart. Reporting it as
    ``unset`` would tell a reader the restore was skipped and hide the failure
    the summary exists to surface.
    """
    failed = next(o for o in RESTORE_OUTCOMES if o.outcome == "failure")
    lines = _render_summary(tmp_path, observation_run_body, failed)

    assert all("`failure`" in line for line in lines), (
        f"a restore step that ran and failed must read as failure; got {lines}"
    )
