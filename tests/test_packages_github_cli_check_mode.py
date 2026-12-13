"""Dry-run and opt-out contracts for the packages role's GitHub CLI tasks.

The post-install assertions must stand aside exactly when a dry run only
predicts a change, because the read-only ``rpm`` queries still see the
unchanged host. The ``when`` clauses are evaluated here with
``task_fires`` rather than matched as text. ``test_packages_github_cli_role.py``
owns the role's static wiring.
"""

import dataclasses
import functools
from pathlib import Path

import pytest
import yaml
from _pytest.mark.structures import ParameterSet
from test_yaml_task_utils import YamlTask, find_yaml_task, load_yaml_tasks, task_fires

GITHUB_CLI_TASKS = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/packages/tasks/github_cli.yml"
)
KEYRING_ASSERTION = "Assert every published signing key is in the RPM keyring"
PACKAGE_ASSERTION = "Assert a single gh package at or above the minimum version"
UNMANAGED_INSTALL = "Install gh from the enabled repositories"
UPSTREAM_BLOCK = "Install GitHub CLI from the upstream repository"
FAIL_TASK = "Fail because upstream gh is unavailable"
INSTALL_TASK = "Install gh at or above the minimum version"

# The tasks that run whatever the opt-out says: one computes the facts the
# others read, the other is the opt-out's own install.
UNGATED_WHEN_UNMANAGED = frozenset({
    "Decide whether the GitHub CLI state can be observed",
    UNMANAGED_INSTALL,
})


@pytest.fixture(scope="module")
def github_cli_tasks() -> list[YamlTask]:
    """Return the parsed GitHub CLI task file."""
    return load_yaml_tasks(GITHUB_CLI_TASKS)


@dataclasses.dataclass(frozen=True, slots=True)
class RunState:
    """What a run knows when the gh state is observable."""

    is_check_mode: bool
    install: bool = False
    key_import: bool = False
    is_foreign: bool = False
    missing: tuple[str, ...] = ()


def observed(state: RunState) -> dict[str, object]:
    """Return the facts a run holds when the gh state is observable."""
    return {
        "ansible_check_mode": state.is_check_mode,
        "packages_gh_is_observable": True,
        "packages_gh_install": {"changed": state.install},
        "packages_gh_key_import": {"changed": state.key_import},
        "packages_gh_is_foreign": state.is_foreign,
        "packages_gh_missing_keys": list(state.missing),
    }


def case(
    assertion: str, label: str, state: RunState, should_assert: bool
) -> ParameterSet:
    """Build one row: whether ``assertion`` runs for a dry or real run state."""
    kind = "keyring" if assertion == KEYRING_ASSERTION else "package"
    return pytest.param(assertion, state, should_assert, id=f"{kind}-{label}")


# A dry run only predicts a package or key change: asserting on the unchanged
# host would fail a dry run that the real run satisfies. A real run, or a dry
# run predicting nothing, must still be validated.
dry = functools.partial(RunState, True)
real = functools.partial(RunState, False)
SKIPPED, RUNS = False, True
ASSERTION_CASES = [
    case(PACKAGE_ASSERTION, "predicts-install", dry(install=True), SKIPPED),
    case(PACKAGE_ASSERTION, "predicts-switch", dry(is_foreign=True), SKIPPED),
    case(PACKAGE_ASSERTION, "dry-converged", dry(), RUNS),
    case(PACKAGE_ASSERTION, "real-installed", real(install=True), RUNS),
    case(PACKAGE_ASSERTION, "real-replaced", real(is_foreign=True), RUNS),
    case(PACKAGE_ASSERTION, "real-unchanged", real(), RUNS),
    case(KEYRING_ASSERTION, "predicts-install", dry(install=True), SKIPPED),
    case(KEYRING_ASSERTION, "predicts-import", dry(key_import=True), SKIPPED),
    case(KEYRING_ASSERTION, "missing-key", dry(missing=("75716059",)), SKIPPED),
    case(KEYRING_ASSERTION, "dry-converged", dry(), RUNS),
    case(
        KEYRING_ASSERTION,
        "real-after-changes",
        real(install=True, key_import=True, missing=("1",)),
        RUNS,
    ),
    case(KEYRING_ASSERTION, "real-unchanged", real(), RUNS),
]


@pytest.mark.parametrize(("assertion", "state", "should_assert"), ASSERTION_CASES)
def test_assertions_wait_for_a_predicted_change(
    github_cli_tasks: list[YamlTask],
    assertion: str,
    state: RunState,
    *,
    should_assert: bool,
) -> None:
    """Each post-install assertion is skipped while a dry run only predicts."""
    task = find_yaml_task(github_cli_tasks, assertion)
    assert task_fires(task, observed(state)) is should_assert, (
        f"{assertion!r} must run exactly when the observed state is final"
    )


def test_assertions_never_run_on_an_unobservable_host(
    github_cli_tasks: list[YamlTask],
) -> None:
    """Neither assertion reads registers that a skipped query never created."""
    state = {"ansible_check_mode": True, "packages_gh_is_observable": False}
    for name in (KEYRING_ASSERTION, PACKAGE_ASSERTION):
        task = find_yaml_task(github_cli_tasks, name)
        assert task_fires(task, state) is False, (
            f"{name!r} must be skipped when the state cannot be observed"
        )


OBSERVABLE = "packages_gh_is_observable | bool"
MANAGED = "packages_gh_manage_upstream | bool"
# Every gated task in github_cli.yml with its whole condition, whitespace
# collapsed. A new or loosened gate must be a reviewed change to this table.
REVIEWED_WHEN = {
    "Download the GitHub CLI signing key": [MANAGED],
    "Import GitHub CLI signing key": [
        (
            "packages_gh_manage_upstream | bool and ( (not ansible_check_mode) "
            "or not packages_gh_key_file.changed )"
        )
    ],
    "Add GitHub CLI repository": [MANAGED],
    "Query the imported signing keys": [OBSERVABLE],
    "Record the published signing keys missing from the keyring": [OBSERVABLE],
    "Import the remaining GitHub CLI signing keys": [
        OBSERVABLE,
        "packages_gh_missing_keys | length > 0",
    ],
    UPSTREAM_BLOCK: [OBSERVABLE],
    "Query the installed gh signature": [OBSERVABLE],
    "Query the installed gh origin": [OBSERVABLE],
    "Record whether the installed gh is signed by another source": [OBSERVABLE],
    "Record whether the installed gh came from another repository": [OBSERVABLE],
    "Record whether the installed gh needs replacing": [OBSERVABLE],
    "Replace a gh installed from another source with the gh-cli build": [
        OBSERVABLE,
        "packages_gh_has_foreign_signature | bool",
    ],
    "Reinstall a gh from another origin from the gh-cli repository": [
        OBSERVABLE,
        "packages_gh_has_foreign_origin | bool",
        "not (packages_gh_has_foreign_signature | bool)",
    ],
    "Query the imported signing keys after any import": [OBSERVABLE],
    KEYRING_ASSERTION: [
        OBSERVABLE,
        (
            "not ( ansible_check_mode and ( "
            "(packages_gh_key_import.changed | default(false)) "
            "or (packages_gh_install.changed | default(false)) "
            "or (packages_gh_missing_keys | length > 0) ) )"
        ),
    ],
    UNMANAGED_INSTALL: [
        "not (packages_gh_manage_upstream | bool)",
        (
            "(not ansible_check_mode) or ( "
            "not (packages_crb_repository.changed | default(false)) "
            "and not (packages_epel_release.changed | default(false)) )"
        ),
    ],
    "Query the installed gh packages": [OBSERVABLE],
    "Query the installed gh origin after any replacement": [OBSERVABLE],
    PACKAGE_ASSERTION: [
        OBSERVABLE,
        (
            "not ( ansible_check_mode and ( "
            "(packages_gh_install.changed | default(false)) "
            "or (packages_gh_is_foreign | bool) ) )"
        ),
    ],
}


def test_when_clauses_are_exactly_the_reviewed_ones() -> None:
    """Every gated task keeps the reviewed condition, whitespace aside."""
    raw = yaml.safe_load(GITHUB_CLI_TASKS.read_text(encoding="utf-8"))
    gated = {
        task["name"]: [
            " ".join(clause.split())
            for clause in (
                [task["when"]] if isinstance(task["when"], str) else task["when"]
            )
        ]
        for task in raw
        if "when" in task
    }
    assert gated == REVIEWED_WHEN, "a gate was added, removed or changed unreviewed"


def test_opt_out_skips_every_managed_task(github_cli_tasks: list[YamlTask]) -> None:
    """With packages_gh_manage_upstream false only the opt-out's tasks fire."""
    state = {
        "ansible_check_mode": False,
        "packages_gh_manage_upstream": False,
        "packages_gh_is_observable": False,
    }
    firing = {t["name"] for t in github_cli_tasks if task_fires(t, state)}
    assert firing == UNGATED_WHEN_UNMANAGED, (
        "key, repository, version and provenance gates must all be skipped"
    )


def test_managed_run_never_uses_the_opt_out_install(
    github_cli_tasks: list[YamlTask],
) -> None:
    """The unmanaged install is skipped when the role manages the repository."""
    task = find_yaml_task(github_cli_tasks, UNMANAGED_INSTALL)
    state = {"ansible_check_mode": False, "packages_gh_manage_upstream": True}
    assert task_fires(task, state) is False, "managed runs must not install from EPEL"


@pytest.mark.parametrize(
    ("is_check_mode", "registers", "should_install"),
    [
        pytest.param(True, {}, True, id="plain-dry-run"),
        pytest.param(
            True, {"packages_epel_release": {"changed": True}}, False, id="dry-epel"
        ),
        pytest.param(
            True, {"packages_crb_repository": {"changed": True}}, False, id="dry-crb"
        ),
        pytest.param(
            False,
            {"packages_epel_release": {"changed": True}},
            True,
            id="real-after-epel",
        ),
        pytest.param(False, {}, True, id="real-run"),
    ],
)
def test_opt_out_install_waits_only_for_predicted_repositories(
    github_cli_tasks: list[YamlTask],
    registers: dict[str, object],
    *,
    is_check_mode: bool,
    should_install: bool,
) -> None:
    """A dry run waits when EPEL or CRB is only predicted; a real run never does."""
    task = find_yaml_task(github_cli_tasks, UNMANAGED_INSTALL)
    state = {
        "ansible_check_mode": is_check_mode,
        "packages_gh_manage_upstream": False,
        "packages_crb_repository": {"changed": False},
        "packages_epel_release": {"changed": False},
        **registers,
    }
    assert task_fires(task, state) is should_install, (
        "the opt-out install must wait for repositories a dry run only predicts"
    )


def test_unavailable_upstream_is_reported_from_the_rescue_path() -> None:
    """The failure message lives in the rescue of the block holding the install."""
    raw = yaml.safe_load(GITHUB_CLI_TASKS.read_text(encoding="utf-8"))
    block_tasks = [task for task in raw if task.get("name") == UPSTREAM_BLOCK]
    assert len(block_tasks) == 1, "the install must sit in one named block"
    block = block_tasks[0]
    assert [t["name"] for t in block["block"]] == [INSTALL_TASK], (
        "the dnf install is the only task whose failure is rescued"
    )
    assert [t["name"] for t in block["rescue"]] == [FAIL_TASK], (
        "the rescue must fail with the no-fallback message"
    )
    top_level = {t.get("name") for t in raw}
    assert FAIL_TASK not in top_level, (
        "the failure must not run outside the rescue, where it would always fire"
    )
    assert "always" not in block, "nothing may soften the rescued failure"
