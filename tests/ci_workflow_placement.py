"""Where a workflow job runs, read from its ``runs-on`` declaration.

A placement is the one field that decides what a lane costs, whether a fork's
pull request can obtain a runner for it, and which provider is billed. It has
four shapes in this estate and the reader models three of them deliberately,
refusing the fourth rather than guessing: a bare label, a list of labels, and a
conditional expression. The conditional expression comes in two forms: one
choosing between two literal arms, and one choosing between a repository
variable (optionally guarded) and a literal default. A runner group, and any
expression that is not one of those shapes, raise
:class:`ci_workflow_reader.WorkflowShapeError`.

Refusing is the whole design. A reader that recorded an unmodelled shape as a
literal would leave a lane placed by something no contract can see, and every
placement contract would then pass or fail on a label GitHub never evaluates.

Parsing primitives live in :mod:`ci_workflow_reader`; the job and step records
that carry a placement live in :mod:`ci_workflow_jobs`. Nothing here touches
the filesystem or the YAML parser.
"""

from __future__ import annotations

import dataclasses as dc
import re
import typing as typ

from ci_workflow_reader import WorkflowShapeError

if typ.TYPE_CHECKING:
    import collections.abc as cabc


# A conditional `runs-on` with two literal arms. The reader keeps the guard as
# well as the arms, because the arms alone cannot tell a fork fallback from an
# event-keyed placement.
RUNS_ON_EXPRESSION: typ.Final = re.compile(
    r"^\$\{\{\s*(?P<guard>.+?)\s*&&\s*'(?P<when_true>[^']+)'"
    r"\s*\|\|\s*'(?P<when_false>[^']+)'\s*\}\}$"
)
# A conditional `runs-on` whose guarded arm is an unquoted reference, such as a
# repository variable. The guard is optional so that an unguarded variable is
# read as such, and the reference is captured whatever its context, so a secret
# selecting the label is visible to a contract that must refuse it.
RUNS_ON_REFERENCE_ARM: typ.Final = re.compile(
    r"^\$\{\{\s*\(\s*(?:(?P<guard>.+?)\s*&&\s*)?"
    r"(?P<arm>[A-Za-z_]\w*(?:\.[\w-]+)+)\s*\)"
    r"\s*\|\|\s*'(?P<default>[^']+)'\s*\}\}$"
)

# The placement every public job must carry: the fork guard, the repository
# variable that names the private runner, and the GitHub-hosted default. The
# guard is what keeps a fork's pull request off the private runner, because a
# fork cannot obtain one. The default is what a repository without the variable
# gets, so an unset variable must fall back to hosted rather than fail.
REVIEWED_PUBLIC_GUARD: typ.Final = "!github.event.pull_request.head.repo.fork"
REVIEWED_PUBLIC_ARM: typ.Final = "vars.CI_RUNNER_LABEL"
REVIEWED_PUBLIC_DEFAULT: typ.Final = "ubuntu-latest"
REVIEWED_PUBLIC_RUNS_ON: typ.Final = (
    f"${{{{ ({REVIEWED_PUBLIC_GUARD} && {REVIEWED_PUBLIC_ARM})"
    f" || '{REVIEWED_PUBLIC_DEFAULT}' }}}}"
)
# The class a job's record names. A hosted placement is recorded under its own
# name rather than as the label, because the measurement was taken on a
# different shape and must not read as if it were the hosted runner.
REVIEWED_HOSTED_CLASS: typ.Final = "github-hosted"
# The class the placement took, recorded beside the runs-on placement it
# mirrors: the variable's value when it names a runner other than the hosted
# label on a pull request that is not from a fork, and the hosted class
# otherwise.
REVIEWED_PUBLIC_RUNNER_CLASS: typ.Final = (
    f"${{{{ ({REVIEWED_PUBLIC_GUARD} && {REVIEWED_PUBLIC_ARM}"
    f" != '{REVIEWED_PUBLIC_DEFAULT}' && {REVIEWED_PUBLIC_ARM})"
    f" || '{REVIEWED_HOSTED_CLASS}' }}}}"
)


@dc.dataclass(frozen=True, slots=True)
class RunnerPlacement:
    """Where a job runs, as its ``runs-on`` declares it.

    Attributes
    ----------
    guard
        The expression deciding between the labels, or ``None`` when the
        placement is unconditional. Kept as text: a contract that read only
        the labels could not tell a fork fallback from an event-keyed
        placement, and those are different decisions.
    declaration
        The value as YAML handed it over, for a placement written as one
        string, and ``None`` for a list of labels. Kept because the parse
        deliberately tolerates whitespace, including a line break a folded
        scalar failed to fold away, and a contract may want to refuse what
        the reader accepts.
    arm
        The unquoted reference the guarded arm yields, such as
        ``vars.CI_RUNNER_LABEL``, or ``None`` when no arm is a reference. A
        contract reads it to tell a repository variable from a secret, which
        the text of the expression alone would not make plain.
    labels
        The literal labels the job can run on, and only those: a reference arm
        names no label until the repository or the secret is read, so it is
        recorded in ``arm`` instead. For a literal placement these are the
        labels in declaration order; for a two-arm expression they are the arms
        in expression order, the guarded one first, so a contract can reject a
        pair that was swapped.
    """

    guard: str | None
    labels: tuple[str, ...]
    declaration: str | None
    arm: str | None = None


def _expression_placement(value: str, coordinate: str) -> RunnerPlacement:
    """Read a conditional ``runs-on`` expression in either modelled form.

    A wrapped expression must read the same as a single-line one, so the
    whitespace between the guard and its arms is matched as whitespace,
    whether YAML left a space or a line break there. The two forms are tried
    in turn: the literal-arm form first, because a quoted arm can never be
    mistaken for a reference.

    Returns
    -------
    RunnerPlacement
        The guard and the arms, guarded arm first, so a contract can reject a
        pair that was swapped.

    Raises
    ------
    WorkflowShapeError
        When the expression is in neither modelled form. Reading an unmodelled
        expression as a literal label would leave a lane placed by something no
        contract can see.
    """
    text = value.strip()
    if (literal := RUNS_ON_EXPRESSION.match(text)) is not None:
        return RunnerPlacement(
            guard=literal["guard"],
            labels=(literal["when_true"], literal["when_false"]),
            declaration=value,
        )
    if (reference := RUNS_ON_REFERENCE_ARM.match(text)) is not None:
        return RunnerPlacement(
            guard=reference["guard"],
            labels=(reference["default"],),
            declaration=value,
            arm=reference["arm"],
        )
    message = (
        f"{coordinate}: runs-on expression {value!r} is not a guard with two "
        "literal labels, nor a variable with a literal default"
    )
    raise WorkflowShapeError(message)


def _list_placement(labels: list[str], coordinate: str) -> RunnerPlacement:
    """Read a ``runs-on`` written as a list of labels.

    GitHub permits an expression among the entries, so a list is not
    self-evidently a set of literal labels. One recorded as a literal would
    read to every contract as a runner named ``${{ inputs.chosen-os }}``,
    which no job can be placed on and which hides the runners the expression
    can actually select. The list form is refused rather than guessed at, for
    the same reason a runner group is: a contract that silently examines less
    of the tree than it claims is worse than none.

    Returns
    -------
    RunnerPlacement
        The labels in declaration order.

    Raises
    ------
    WorkflowShapeError
        When an entry contains an expression, or when the list is empty,
        which places the job nowhere a contract can assert.
    """
    if not labels:
        message = f"{coordinate}: runs-on must name at least one label"
        raise WorkflowShapeError(message)
    expressions = [label for label in labels if "${{" in label]
    if expressions:
        message = (
            f"{coordinate}: runs-on list entries {expressions!r} are "
            "expressions, and the runners they select are not modelled here"
        )
        raise WorkflowShapeError(message)
    return RunnerPlacement(guard=None, labels=tuple(labels), declaration=None)


def runner_placement(
    job: cabc.Mapping[str, object], coordinate: str
) -> RunnerPlacement:
    """Read where a job runs.

    The one public reader here. :mod:`ci_workflow_jobs` calls it once per job
    and keeps the result on the record; nothing else needs the three private
    shape readers behind it.

    Parameters
    ----------
    job
        A parsed job mapping.
    coordinate
        ``workflow:job`` text used in any error raised.

    Returns
    -------
    RunnerPlacement
        The parsed placement.

    Raises
    ------
    WorkflowShapeError
        When ``runs-on`` is neither a string, nor a list of strings, nor the
        conditional shape above, or when a list entry is an expression. A
        runner group is deliberately not modelled.
    """
    match job.get("runs-on"):
        case str() as value if "${{" in value:
            return _expression_placement(value, coordinate)
        case str() as label:
            return RunnerPlacement(guard=None, labels=(label,), declaration=label)
        case list() as labels if all(isinstance(entry, str) for entry in labels):
            return _list_placement(typ.cast("list[str]", labels), coordinate)
        case other:
            message = (
                f"{coordinate}: runs-on must be a string or a list of strings, "
                f"got {other!r}"
            )
            raise WorkflowShapeError(message)
