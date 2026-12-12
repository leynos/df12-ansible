"""Hold the toolchain recorder inside the resolution the gate executed.

The "Record the executed toolchain" step reports the versions the scenarios
ran with, which are only evidence if they describe the environment the gate
actually used. The step and `make test-podman` therefore have to reach *the
same resolution*, and this module is what keeps them there.

The step used to restate the gate's requirement set as its own
``uv run --no-project --with ...`` list, and these tests compared the two
lists as sets. That kept the two spellings equal but left both unanchored: uv
re-resolved the list on every run, and narrowing the committed lock without
narrowing the list would have left the step installing a release the lock had
dropped while still reporting it as the scenarios' toolchain. The property
worth asserting is therefore the stronger one -- that there is no second list
at all, and that both commands name the same locked project.

`--locked` and `--project` are asserted rather than a resolved version set
because they are what decide *which* resolution runs; a version comparison
would pass on the day it was written and say nothing about the next run.
"""

from __future__ import annotations

import re
import typing as typ

import yaml  # type: ignore[import-untyped]  # PyYAML has no type information.
from coderabbit_cli_test_utils import MAKEFILE, REPO_ROOT

MOLECULE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "molecule.yml"
TOOLCHAIN_RECORD_STEP = "Record the executed toolchain"
# The Makefile variable holding the gate's locked runner, and the variable
# naming the toolchain project it resolves. Both are read rather than restated
# so a project move or a driver-extra change does not have to be copied here.
RUNNER_VARIABLE = "MOLECULE_TOOLCHAIN_RUN"
PROJECT_VARIABLE = "MOLECULE_TOOLCHAIN_PROJECT"

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# A `--with` requirement is one shell word, optionally quoted, after the flag.
_REQUIREMENT = re.compile(r"--with\s+(?P<requirement>'[^']*'|\"[^\"]*\"|\S+)")


def _requirements(text: str) -> set[str]:
    """Return the requirement names named by each `--with` in *text*.

    Returns
    -------
    set of str
        The requirement words with their shell quoting removed, so
        `'molecule-plugins[podman]'` and `molecule-plugins[podman]` compare
        equal.
    """
    return {
        match.group("requirement").strip("'\"") for match in _REQUIREMENT.finditer(text)
    }


def _makefile_value(variable: str) -> str:
    """Return *variable* as the Makefile assigns it, continuations joined.

    Every assignment form is accepted -- ``=``, ``?=`` and ``:=`` -- because
    the overridable and immediate forms are both in use for the variables read
    here, and a reader that matched only ``=`` would report a defined variable
    as missing.

    A variable the Makefile does not assign fails the calling test rather than
    returning an empty string, so a rename is a failure here rather than a
    silently vacuous comparison.
    """
    lines = MAKEFILE.read_text(encoding="utf-8").splitlines()
    opening = re.compile(rf"^{re.escape(variable)}\s*[:?]?=")
    start = next(
        (index for index, line in enumerate(lines) if opening.match(line)), None
    )
    assert start is not None, f"the Makefile must assign {variable}"
    pieces = [opening.sub("", lines[start], count=1)]
    index = start
    while pieces[-1].rstrip().endswith("\\") and index + 1 < len(lines):
        index += 1
        pieces.append(lines[index])
    return " ".join(piece.rstrip("\\").strip() for piece in pieces).strip()


def _recorder_step() -> cabc.Mapping[str, object]:
    """Return the workflow step that records the executed toolchain.

    The step is required to be present exactly once; a workflow that no longer
    carries it fails the calling test.
    """
    workflow = yaml.safe_load(MOLECULE_WORKFLOW.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["rocky10-podman"]["steps"]
    found = [step for step in steps if step.get("name") == TOOLCHAIN_RECORD_STEP]
    assert len(found) == 1, (
        f"the Molecule lane must carry exactly one {TOOLCHAIN_RECORD_STEP!r} step"
    )
    return found[0]


def test_recorder_resolves_through_the_same_locked_project_as_the_gate() -> None:
    """A record of a different resolution is evidence of nothing.

    Both the gate and the recorder name the toolchain project through
    ``--project`` and both pass ``--locked``, so they read one committed
    resolution rather than two that happen to agree today. The project is
    compared against the Makefile's variable rather than to a literal, so
    retargeting the gate moves the recorder with it.
    """
    command = str(_recorder_step()["run"])
    project = _makefile_value(PROJECT_VARIABLE)

    assert "--locked" in command, (
        "the recorder must pass --locked; without it uv re-resolves beside the "
        "lock and the versions it records describe no committed resolution"
    )
    assert f"--project {project}" in command, (
        f"the recorder must resolve the same project the gate does ({project!r}); "
        "a different project is a different set of versions"
    )
    # The runner spells it through `$(abspath $(MOLECULE_TOOLCHAIN_PROJECT))`
    # rather than the bare value, which is why this reads the variable name
    # rather than the expanded path: the point is that the runner's project is
    # the one read above, not a second literal that could be retargeted alone.
    assert f"$({PROJECT_VARIABLE})" in _makefile_value(RUNNER_VARIABLE), (
        "the gate's own runner must name that project too, or this test is "
        "comparing the recorder against nothing"
    )


def test_recorder_names_no_requirement_of_its_own() -> None:
    """The lock supplies the toolchain; a second list would be free to drift.

    This is the assertion the retired set-equality test could not make. Two
    lists that agree today are still two lists, and only one of them was
    checked against a commit.
    """
    command = str(_recorder_step()["run"])

    assert not _requirements(command), (
        "the recorder must not name its own requirements: a --with list is "
        "resolved afresh on every run and is anchored to no committed file, so "
        "it can install a release the lock has dropped while still reporting "
        "the scenarios' versions"
    )


def test_recorder_shares_the_gate_store_and_interpreter() -> None:
    """Sharing the store is what makes a warm run's versions the gate's ones."""
    environment = typ.cast("cabc.Mapping[str, object]", _recorder_step()["env"])
    assert environment["UV_CACHE_DIR"] == ".uv-cache", (
        "the recorder must resolve into the gate's own uv store"
    )
    assert environment["UV_TOOL_DIR"] == ".uv-tools", (
        "the recorder must resolve into the gate's own tool directory"
    )
    # The managed-interpreter preference is not set here, and must not be: the
    # locked project declares it in its manifest, where it scopes the choice to
    # resolving that project. This mirrors the runner, which is also forbidden
    # from carrying it as a shell prefix. Setting it on the step would export
    # it to every process the recorder launches instead.
    assert "UV_PYTHON_PREFERENCE" not in environment, (
        "the managed-interpreter preference belongs in the locked project's "
        "manifest; on the step it is inherited by every child process the "
        "recorder launches"
    )
