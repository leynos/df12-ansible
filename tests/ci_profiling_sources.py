"""What the instrumentation *reads*, as opposed to what a workflow declares.

:mod:`ci_profiling_workflow` answers questions about
``.github/workflows/molecule.yml`` by parsing it. This module answers a
different question about a different file: the profiling scripts are the code
that runs, and a contract about them has to read them rather than a second
copy of the same names written in the test tree. Two copies of a variable list
agree with each other whether or not either agrees with the module that runs,
so a contract comparing a workflow against a restated list would assert
nothing about production.

The parse here is deliberately shallow and its limits are worth stating, since
a contract reading it should know what it is trusting. It finds string literal
arguments to a call named :data:`ENVIRONMENT_READER`, which is how
``ci_environment_fingerprint`` asks for an allowed variable. A restructuring
that changed what the module reads without changing those call sites would be
missed; a module that stopped making such calls at all yields an empty set,
which the calling contract refuses rather than reads as agreement.

Only :func:`environment_variables_read` is public. A helper that returned the
parsed tree would invite a contract to reach into the module's structure, and
the point of reading source is to ask the narrowest question that the code can
answer.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

import ast
import typing as typ

from ci_workflow_reader import REPO_ROOT, WorkflowShapeError

__all__ = [
    "ENVIRONMENT_READER",
    "FINGERPRINT_SCRIPT",
    "RUNNER_PROVIDED_PREFIXES",
    "environment_variables_read",
]

# The script whose environment reads are the subject. Named here, and not
# derived from a directory listing, so a module moved or renamed without this
# following it fails loudly instead of being skipped.
FINGERPRINT_SCRIPT: typ.Final = REPO_ROOT / "scripts" / "ci_environment_fingerprint.py"
# The function that script calls to read one allowed variable. Matched by name
# because that is the seam the question is about: a variable read some other
# way is not covered, which the caller's emptiness check turns into a failure
# rather than into a silent pass.
ENVIRONMENT_READER: typ.Final = "_environment"
# The two families of environment variable the runner supplies to every step of
# every run, and which no lane therefore has to declare. Named as prefixes
# rather than enumerated because the enumeration is the runner's to change: a
# new ``GITHUB_*`` variable the fingerprint starts reading is supplied without
# a workflow edit, and a check that demanded a declaration for it would fail on
# a lane that was already correct.
RUNNER_PROVIDED_PREFIXES: typ.Final = ("GITHUB_", "RUNNER_")


def environment_variables_read() -> frozenset[str]:
    """Return every environment variable the fingerprint script reads.

    Returns
    -------
    frozenset[str]
        The literal names passed to :data:`ENVIRONMENT_READER` anywhere in
        :data:`FINGERPRINT_SCRIPT`.

    Raises
    ------
    WorkflowShapeError
        When the script is missing, or cannot be parsed as Python. Both are
        failures of the thing being measured rather than of the measurement,
        and both would otherwise surface as a contract failing over a fixture.
    """
    try:
        source = FINGERPRINT_SCRIPT.read_text(encoding="utf-8")
    except OSError as error:
        message = f"{FINGERPRINT_SCRIPT} could not be read: {error}"
        raise WorkflowShapeError(message) from error
    try:
        tree = ast.parse(source, filename=str(FINGERPRINT_SCRIPT))
    except SyntaxError as error:
        message = f"{FINGERPRINT_SCRIPT} is not parseable Python: {error}"
        raise WorkflowShapeError(message) from error
    return _environment_names(tree)


def _environment_names(tree: ast.Module) -> frozenset[str]:
    """Return the literal names passed to :data:`ENVIRONMENT_READER` in *tree*.

    Separated from the read-and-parse above so that each function carries one
    question: whether the subject is usable at all, and what its calls name.

    Parameters
    ----------
    tree
        A parsed Python module to search.

    Returns
    -------
    frozenset[str]
        Every string literal passed as a positional argument to a call of
        :data:`ENVIRONMENT_READER`. A call with no such argument contributes
        nothing, which the caller's emptiness check turns into a failure.
    """
    return frozenset(
        argument.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == ENVIRONMENT_READER
        for argument in node.args
        if isinstance(argument, ast.Constant) and isinstance(argument.value, str)
    )
