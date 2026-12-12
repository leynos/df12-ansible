"""Contract tests for the workflows that run in the public repository (``REQ-NO-SECRETS-CI``).

RFC 0003 section 6.2 requires public CI to need no secret and to keep a
read-only token, and ADR 0025 decision D4 places public repositories on
GitHub-hosted runners. These tests read every workflow the exported tree
carries (private workflows are named ``site-*.yml`` and are not read here) and
hold that:

- no value refers to a secret, and no job passes secrets to a callee;
- the workflow token's ``contents`` scope is read-only everywhere;
- no job holds a write permission, save the one named exception; and
- every job's ``runs-on`` is the reviewed expression: the GitHub-hosted label,
  unless a repository variable names another runner for every pull request
  that is not from a fork.

Each judgement is a pure function over parsed documents, and a planted
document in the same module shows it can fail.
"""

from __future__ import annotations

import copy
import typing as typ

import pytest
from ci_workflow_jobs import job_records
from ci_workflow_placement import (
    REVIEWED_PUBLIC_ARM,
    REVIEWED_PUBLIC_DEFAULT,
    REVIEWED_PUBLIC_GUARD,
    REVIEWED_PUBLIC_RUNS_ON,
)
from ci_workflow_reader import repository_documents

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ci_workflow_placement import RunnerPlacement

type Documents = cabc.Mapping[str, cabc.Mapping[str, object]]

# The one write permission a public workflow may hold, named by workflow and
# job: the operator-dispatched comment lane posts on a pull request. Every
# other write is a failure.
ALLOWED_WRITES: typ.Final = {
    ("delayed-pr-comment.yml", "delayed-comment"): frozenset({"pull-requests"}),
}


def _walk(node: object) -> cabc.Iterator[tuple[str, object]]:
    """Yield every ``(key, value)`` pair and every bare string below *node*."""
    match node:
        case dict():
            for key, value in node.items():
                yield str(key), value
                yield from _walk(value)
        case list():
            for item in node:
                yield from _walk(item)
        case str():
            yield "", node


def secret_references(documents: Documents) -> list[str]:
    """Return each place a workflow reads or hands on a secret.

    Parameters
    ----------
    documents : Documents
        Parsed workflows keyed by file name.

    Returns
    -------
    list[str]
        ``workflow: reason`` entries; empty when the workflows need none. The
        built-in ``GITHUB_TOKEN`` is the token, not a secret to provision.
    """
    found: list[str] = []
    for name, document in documents.items():
        for key, value in _walk(document):
            if key == "secrets":
                found.append(f"{name}: a `secrets:` key passes secrets to a callee")
            elif isinstance(value, str) and "secrets." in value:
                token_only = value.replace("secrets.GITHUB_TOKEN", "")
                if "secrets." in token_only:
                    found.append(f"{name}: {value.strip()!r} reads a secret")
    return found


def _scopes(value: object) -> dict[str, str]:
    """Return a ``permissions`` mapping, or an empty one when it is absent."""
    return (
        {str(scope): str(level) for scope, level in value.items()}
        if isinstance(value, dict)
        else {}
    )


def permission_violations(documents: Documents) -> list[str]:
    """Return every way a workflow's token exceeds read-only ``contents``.

    Parameters
    ----------
    documents : Documents
        Parsed workflows keyed by file name.

    Returns
    -------
    list[str]
        ``workflow[:job]: reason`` entries; empty when the contract holds.
    """
    found: list[str] = []
    for name, document in documents.items():
        top = document.get("permissions")
        if _scopes(top).get("contents") != "read":
            found.append(f"{name}: top-level permissions must set `contents: read`")
        jobs = typ.cast("dict[str, dict[str, object]]", document.get("jobs", {}))
        for job_id, job in jobs.items():
            allowed = ALLOWED_WRITES.get((name, job_id), frozenset())
            scopes = _scopes(top) | _scopes(job.get("permissions"))
            found.extend(
                f"{name}:{job_id}: `{scope}: {level}` is a write permission"
                for scope, level in scopes.items()
                if level == "write" and scope not in allowed
            )
            if scopes.get("contents") not in {"read", None}:
                found.append(f"{name}:{job_id}: `contents` must be read-only")
    return found


def _shape_fault(placement: RunnerPlacement) -> str | None:
    """Name how a placement's shape departs from the reviewed one.

    The checks run from the most basic departure to the most specific, so a
    literal label reports as a literal label rather than as a missing guard.

    Parameters
    ----------
    placement : RunnerPlacement
        The parsed ``runs-on`` of one public job.

    Returns
    -------
    str | None
        A phrase completing "runs-on ...", or ``None`` when the shape is the
        reviewed one.
    """
    if placement.declaration is None:
        return "is a list of labels, not the reviewed expression"
    if "secrets." in placement.declaration:
        return "reads a secret to choose its runner"
    if placement.arm is None:
        return (
            f"names the literal runner {placement.labels}, not the reviewed expression"
        )
    if placement.guard is None:
        return "has no fork guard, so a fork's pull request could take the variable"
    if placement.guard != REVIEWED_PUBLIC_GUARD:
        return f"has guard {placement.guard!r}, not the fork guard"
    return None


def _operand_fault(placement: RunnerPlacement) -> str | None:
    """Name how a placement's variable, default or text departs from reviewed.

    Parameters
    ----------
    placement : RunnerPlacement
        A placement whose shape ``_shape_fault`` has already accepted.

    Returns
    -------
    str | None
        A phrase completing "runs-on ...", or ``None`` when every operand is the
        reviewed one.
    """
    if placement.arm != REVIEWED_PUBLIC_ARM:
        return f"selects {placement.arm!r}, not the runner variable"
    if placement.labels != (REVIEWED_PUBLIC_DEFAULT,):
        return f"falls back to {placement.labels}, not {REVIEWED_PUBLIC_DEFAULT!r}"
    if " ".join(str(placement.declaration).split()) != REVIEWED_PUBLIC_RUNS_ON:
        return "is not the reviewed expression text"
    return None


def _placement_fault(placement: RunnerPlacement) -> str | None:
    """Name the first way a placement departs from the reviewed one, or ``None``."""
    return _shape_fault(placement) or _operand_fault(placement)


def runner_violations(documents: Documents) -> list[str]:
    """Return every public job whose ``runs-on`` is not the reviewed expression.

    Parameters
    ----------
    documents : Documents
        Parsed workflows keyed by file name.

    Returns
    -------
    list[str]
        ``workflow:job: reason`` entries; empty when every job is placed as
        reviewed.
    """
    return [
        f"{record.workflow}:{record.job_id}: runs-on {fault}"
        for record in job_records(documents)
        if (fault := _placement_fault(record.placement)) is not None
    ]


def _workflow(*, runs_on: str = REVIEWED_PUBLIC_RUNS_ON) -> dict[str, object]:
    """Build a minimal compliant workflow document for the negative controls."""
    return {
        "permissions": {"contents": "read"},
        "jobs": {"gate": {"runs-on": runs_on, "steps": [{"run": "make test"}]}},
    }


def test_public_workflows_need_no_secret() -> None:
    """No public workflow references a secret or passes secrets on."""
    assert not secret_references(repository_documents()), (
        f"public CI must need no secret: {secret_references(repository_documents())}"
    )


def test_public_workflows_keep_contents_read_only() -> None:
    """Every public workflow has a read-only ``contents`` scope and no stray write."""
    violations = permission_violations(repository_documents())
    assert not violations, f"public CI must stay read-only: {violations}"


def test_public_workflows_use_the_reviewed_placement() -> None:
    """Every public job's ``runs-on`` is the reviewed expression, text and parse."""
    violations = runner_violations(repository_documents())
    assert not violations, f"public CI must use the reviewed placement: {violations}"


def test_the_named_write_exception_exists() -> None:
    """The allow-list names a job that is really there, so it cannot go stale."""
    documents = repository_documents()
    for workflow, job_id in ALLOWED_WRITES:
        jobs = typ.cast("dict[str, object]", documents[workflow]["jobs"])
        assert job_id in jobs, f"{workflow}:{job_id} is allowed but no longer exists"


def test_the_clean_control_workflow_passes_every_judgement() -> None:
    """The planted-fault documents below are each one edit away from this one."""
    clean = {"clean.yml": _workflow()}
    assert not secret_references(clean), "a clean workflow reads no secret"
    assert not permission_violations(clean), "a clean workflow is read-only"
    assert not runner_violations(clean), "a clean workflow is placed as reviewed"


@pytest.mark.parametrize(
    "secret_expression",
    ["${{ secrets.DEPLOY_KEY }}", "x ${{ secrets.GITHUB_TOKEN }} ${{ secrets.OTHER }}"],
)
def test_a_planted_secret_is_detected(secret_expression: str) -> None:
    """A workflow that reads a secret is reported."""
    document = _workflow()
    document["env"] = {"TOKEN": secret_expression}
    assert secret_references({"planted.yml": document}), (
        "a secret read must be reported, or the check passes vacuously"
    )


def test_the_built_in_token_is_not_a_secret() -> None:
    """``secrets.GITHUB_TOKEN`` alone is accepted."""
    document = _workflow()
    document["env"] = {"GH_TOKEN": "${{ secrets.GITHUB_TOKEN }}"}
    assert not secret_references({"token.yml": document}), (
        "the built-in token is not a secret to provision"
    )


def test_a_planted_secrets_key_is_detected() -> None:
    """Passing secrets to a reusable workflow is reported."""
    document = copy.deepcopy(_workflow())
    typ.cast("dict[str, dict[str, object]]", document["jobs"])["gate"]["secrets"] = (
        "inherit"
    )
    assert secret_references({"planted.yml": document}), (
        "a `secrets:` key must be reported"
    )


@pytest.mark.parametrize(
    "mutation",
    ["no-permissions", "write-all", "contents-write", "job-write"],
)
def test_a_planted_permission_fault_is_detected(mutation: str) -> None:
    """Each way of widening the token is reported."""
    document = _workflow()
    jobs = typ.cast("dict[str, dict[str, object]]", document["jobs"])
    match mutation:
        case "no-permissions":
            del document["permissions"]
        case "write-all":
            document["permissions"] = {"contents": "read", "packages": "write"}
        case "contents-write":
            jobs["gate"]["permissions"] = {"contents": "write"}
        case _:
            jobs["gate"]["permissions"] = {"issues": "write"}
    assert permission_violations({"planted.yml": document}), (
        f"{mutation} must be reported, or the check passes vacuously"
    )


PLANTED_RUNNER_FAULTS: typ.Final = {
    "literal-private-label": "ubicloud-standard-2",
    "literal-self-hosted": "self-hosted",
    "literal-macos": "macos-latest",
    "literal-other-hosted-image": "ubuntu-22.04",
    "missing-fork-guard": "${{ (vars.CI_RUNNER_LABEL) || 'ubuntu-latest' }}",
    "different-default-label": (
        "${{ (!github.event.pull_request.head.repo.fork && vars.CI_RUNNER_LABEL)"
        " || 'ubuntu-22.04' }}"
    ),
    "secrets-based-label": (
        "${{ (!github.event.pull_request.head.repo.fork && secrets.RUNNER_LABEL)"
        " || 'ubuntu-latest' }}"
    ),
}


@pytest.mark.parametrize(
    "runs_on", PLANTED_RUNNER_FAULTS.values(), ids=PLANTED_RUNNER_FAULTS.keys()
)
def test_a_planted_runner_fault_is_detected(runs_on: str) -> None:
    """Each way of departing from the reviewed placement is reported."""
    document = _workflow(runs_on=runs_on)
    assert runner_violations({"planted.yml": document}), (
        f"{runs_on!r} must be reported, or the check passes vacuously"
    )


def test_the_reviewed_expression_is_accepted() -> None:
    """The reviewed expression alone passes, so the faults above are the cause."""
    assert not runner_violations({"reviewed.yml": _workflow()}), (
        "the reviewed expression must not be reported"
    )
