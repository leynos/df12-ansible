"""Molecule scenario wiring and happy-path contracts for the CodeRabbit CLI role.

The assertions here parse the scenario's YAML and read typed fields, so a
scenario that keeps a fragment's prose but stops asserting the underlying
state fails. Scenario ordering is checked by task index rather than by string
position, which keeps the destroy-then-reinstall idempotence sequence honest.

Partial-state and expected-failure coverage lives in
``test_coderabbit_cli_role_molecule_edges.py``; both modules read the scenario
through ``coderabbit_cli_molecule_contract.py``.
"""

import typing as typ
from pathlib import Path

from coderabbit_cli_molecule_contract import (
    CONVERGE_PLAYBOOK,
    FIXTURE_RELEASE_URL,
    FIXTURE_TOKEN,
    FIXTURE_VERSION_OUTPUT,
    ROLE_APPLICATION_VARS,
    VERIFY_PLAYBOOK,
    assert_conditions,
    playbook_strings,
    role_application_vars,
    verify_tasks,
)
from coderabbit_cli_test_utils import REPO_ROOT
from test_yaml_task_utils import (
    find_yaml_task,
    iter_yaml_tasks,
    load_yaml_tasks,
    task_module,
)


def test_molecule_verify_checks_the_installed_cli_and_alias() -> None:
    """Verify the scenario observes the managed binary, its alias, and ownership."""
    tasks = verify_tasks()
    version_conditions = assert_conditions(
        find_yaml_task(tasks, "Assert CodeRabbit CLI version fixture runs")
    )
    alias_conditions = assert_conditions(
        find_yaml_task(tasks, "Assert CodeRabbit CLI alias points at binary")
    )
    binary_conditions = assert_conditions(
        find_yaml_task(tasks, "Assert CodeRabbit CLI binary permissions")
    )

    assert version_conditions == [
        f"coderabbit_cli_version_result.stdout == '{FIXTURE_VERSION_OUTPUT}'"
    ], "the scenario must observe the fixture binary's version output"
    assert alias_conditions == [
        "coderabbit_cli_alias.stat.islnk",
        (
            "(coderabbit_cli_alias.stat.lnk_source | realpath) == "
            "(([verify_home_dir, '.local', 'bin', 'coderabbit'] | path_join) | realpath)"
        ),
        "coderabbit_cli_alias.stat.pw_name == verify_owner_user",
        "coderabbit_cli_alias.stat.gr_name == verify_owner_user",
    ], "the alias must be asserted as a link owned by the managed owner"
    assert binary_conditions == [
        "coderabbit_cli_binary.stat.exists",
        "coderabbit_cli_binary.stat.executable",
        "coderabbit_cli_binary.stat.pw_name == verify_owner_user",
        "coderabbit_cli_binary.stat.gr_name == verify_owner_user",
    ], (
        "the binary must be asserted to exist, be executable, and be owned by "
        "the managed owner"
    )


def test_molecule_verify_checks_the_authenticated_credential_file() -> None:
    """Verify the scenario observes a redacted, owner-only credential file."""
    conditions = assert_conditions(
        find_yaml_task(verify_tasks(), "Assert CodeRabbit CLI was authenticated")
    )

    assert conditions == [
        "coderabbit_cli_verify_auth_file.stat.exists",
        "coderabbit_cli_verify_auth_file.stat.mode == '0600'",
        "coderabbit_cli_verify_auth_file.stat.pw_name == verify_owner_user",
        "coderabbit_cli_verify_auth_file.stat.gr_name == verify_owner_user",
    ], (
        "the credential file must be asserted to exist, be owner-read-only, "
        "and be owned by the managed owner"
    )


def test_molecule_verify_reinstalls_to_assert_module_result_and_idempotence() -> None:
    """Verify the scenario removes artefacts, reinstalls, then reruns the role."""
    tasks = verify_tasks()
    names = [task.get("name") for task in tasks]

    # The removal tasks must precede both reinstall tasks, and the
    # changed/unchanged assertions must follow their respective reinstalls.
    first_reinstall = names.index("Rerun CodeRabbit CLI role to capture module result")
    second_reinstall = names.index(
        "Rerun CodeRabbit CLI role again to verify idempotence"
    )
    assert names.index("Remove CodeRabbit CLI binary before installer output check") < (
        first_reinstall
    ), "the scenario must remove the binary before asserting a fresh install"
    assert names.index("Remove CodeRabbit auth file before reinstall check") < (
        first_reinstall
    ), "the scenario must remove the credential file before asserting a fresh install"
    assert (
        first_reinstall
        < names.index("Assert module result from first converge is stable and redacted")
        < second_reinstall
        < names.index("Assert module is unchanged after the first converge")
    ), "the scenario must assert changed, then unchanged, across two reruns"


def test_molecule_verify_asserts_result_stability_and_redaction() -> None:
    """Verify the module result stays stable, path-accurate, and secret-free."""
    conditions = assert_conditions(
        find_yaml_task(
            verify_tasks(),
            "Assert module result from first converge is stable and redacted",
        )
    )

    assert "coderabbit_cli_install is changed" in conditions, (
        "a fresh install must report a change"
    )
    assert (
        "coderabbit_cli_install.binary_path == verify_home_dir ~ '/.local/bin/coderabbit'"
        in conditions
    ), "the module result must report the configured binary path"
    assert (
        f"'{FIXTURE_TOKEN}' not in (coderabbit_cli_install | to_json)" in conditions
    ), "the module result must not leak the API key"
    unchanged = assert_conditions(
        find_yaml_task(
            verify_tasks(), "Assert module is unchanged after the first converge"
        )
    )
    assert unchanged == ["coderabbit_cli_install is not changed"], (
        "the second rerun must report no change"
    )


def test_molecule_verify_runs_the_agent_review_fixture() -> None:
    """Verify the scenario exercises the agent review mode the role enables."""
    review = find_yaml_task(verify_tasks(), "Run CodeRabbit CLI agent review fixture")
    argv = task_module(review, "ansible.builtin.command").get("argv")

    assert isinstance(argv, list), "the review fixture must invoke the binary by argv"
    assert typ.cast("list[str]", argv)[1:] == ["review", "--agent"], (
        "the review fixture must exercise the agent review subcommand"
    )
    assert review.get("changed_when") is False, (
        "the review fixture is a read-only probe and must not report a change"
    )
    assert assert_conditions(
        find_yaml_task(verify_tasks(), "Assert CodeRabbit CLI agent mode runs")
    ) == ["coderabbit_cli_review.stdout == '{\"findings\":[]}'"], (
        "the scenario must assert the fixture agent review output"
    )


def test_molecule_reapplies_the_role_with_fixture_variables() -> None:
    """Keep every role application pointed at the scenario's fixtures."""
    overrides = role_application_vars(verify_tasks())

    assert overrides == ROLE_APPLICATION_VARS, (
        "every role application must pin its own fixture variables; "
        f"got {sorted(overrides)!r}"
    )


def test_molecule_converge_uses_the_collection_module_without_a_role_installer() -> (
    None
):
    """Keep Molecule's fixture configuration aligned with the module contract."""
    plays = load_yaml_tasks(CONVERGE_PLAYBOOK)
    play_vars = plays[0].get("vars")
    assert isinstance(play_vars, dict), "the converge play must declare its variables"
    assert typ.cast("dict[str, object]", play_vars) == {
        "coderabbit_cli_user": "root",
        "coderabbit_cli_download_url": FIXTURE_RELEASE_URL,
        "coderabbit_cli_api_key": FIXTURE_TOKEN,
    }, "the converge play must use the deterministic release fixture"
    assert "coderabbit_cli_installer_src" not in playbook_strings(CONVERGE_PLAYBOOK), (
        "Molecule must not configure a role-local installer source"
    )


def test_molecule_verify_does_not_overwrite_the_role_version_variable() -> None:
    """Keep Molecule command results separate from the module version input."""
    registers = [
        task["register"]
        for task in iter_yaml_tasks(verify_tasks())
        if isinstance(task.get("register"), str)
    ]

    assert "coderabbit_cli_version_result" in registers, (
        "verification must keep command output separate from role inputs"
    )
    assert "coderabbit_cli_version" not in registers, (
        "verification must not overwrite the role version variable"
    )


def test_molecule_scenario_lives_under_the_role() -> None:
    """Guard the scenario path constants against a directory mix-up."""
    expected = (
        Path(REPO_ROOT)
        / "ansible/ansible_collections/df12/workstation/roles/coderabbit_cli/molecule/rocky10/verify.yml"
    )
    assert expected == VERIFY_PLAYBOOK, (
        "the scenario path must name the role's own rocky10 verify playbook"
    )
    assert VERIFY_PLAYBOOK.is_file(), "the scenario verify playbook must exist"
    assert CONVERGE_PLAYBOOK.is_file(), "the scenario converge playbook must exist"
