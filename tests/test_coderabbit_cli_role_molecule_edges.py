"""Partial-state and expected-failure contracts for the CodeRabbit CLI scenario.

These tests cover the verification play's edge cases: a binary that is present
while the credential file is missing, a credential file that survives a
reinstall, an operator-written credential file whose mode must be repaired, an
absent API key, an API key the CLI rejects, and the two release roots the
installer must reject: one whose version names a missing archive, and one whose
version metadata is blank. The happy-path and scenario-wiring contracts live in
``test_coderabbit_cli_role_molecule.py``.
"""

from coderabbit_cli_molecule_contract import (
    AUTH_FAILURE_FRAGMENT,
    EXPECTED_FAILURE_PLAN,
    INSTALL_FAILURE_FRAGMENT,
    REJECTED_API_KEY,
    REJECTED_KEY_RETURN_CODE,
    REJECTED_KEY_ROLE_VARS,
    UNAUTHENTICATED_ROLE_VARS,
    VERIFY_PLAYBOOK,
    assert_conditions,
    block_children,
    failed_block_conditions,
    failure_blocks,
    role_application_vars,
    sentinel_blocks,
    verify_tasks,
)
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    task_module,
    task_module_str,
)
from yaml_task_modules import task_module_key


def test_molecule_verify_covers_the_installer_guard_and_creates_guard_edges() -> None:
    """Verify both partial states of the managed binary and credential file."""
    tasks = verify_tasks()

    # Binary present, credential file removed: the installer's executable
    # guard must stop the install while the auth block still runs.
    binary_only = [
        "Remove CodeRabbit auth file leaving the installed binary",
        "Reapply CodeRabbit CLI role with the binary already installed",
        "Assert an installed binary stops installer work but not auth",
    ]
    names = [task.get("name") for task in tasks]
    indexes = [names.index(name) for name in binary_only]
    assert indexes == sorted(indexes), (
        "the binary-present case must remove the credential file, reapply the "
        "role, then assert the installer was skipped"
    )
    installed_conditions = assert_conditions(
        find_yaml_task(
            tasks, "Assert an installed binary stops installer work but not auth"
        )
    )
    assert installed_conditions == ["coderabbit_cli_install is not changed"], (
        "an installed binary must stop the installer's work"
    )
    auth_conditions = assert_conditions(
        find_yaml_task(tasks, "Assert auth ran despite the skipped installer")
    )
    assert "coderabbit_cli_binary_only_auth.stat.exists" in auth_conditions, (
        "the credential file must reappear when only it was removed"
    )

    # Credential file present, binary removed: the installer must run and the
    # `creates` guard must leave the credential file untouched.
    credential_only = [
        "Remove the CodeRabbit CLI binary but keep the credential file",
        "Reapply CodeRabbit CLI role with only the credential file present",
        "Assert a missing binary reinstalls without reauthenticating",
    ]
    indexes = [names.index(name) for name in credential_only]
    assert indexes == sorted(indexes), (
        "the credential-only case must remove the binary, reapply the role, "
        "then assert the reinstall"
    )
    reinstall_conditions = assert_conditions(
        find_yaml_task(
            tasks, "Assert a missing binary reinstalls without reauthenticating"
        )
    )
    assert "coderabbit_cli_install is changed" in reinstall_conditions, (
        "a missing binary must be reinstalled"
    )
    assert any("checksum ==" in condition for condition in reinstall_conditions), (
        "the credential file's contents must be proven untouched by the reinstall"
    )

    # Both artefacts present: nothing for the installer to do.
    assert assert_conditions(
        find_yaml_task(tasks, "Assert the role is a no-op with both artefacts present")
    ) == ["coderabbit_cli_install is not changed"], (
        "a fully converged host must report no installer change"
    )


def test_molecule_verify_repairs_a_pre_existing_credential_file_mode() -> None:
    """Verify an operator-written credential file keeps its content and mode 0600."""
    tasks = verify_tasks()
    fixture = "Write an operator credential file with a permissive mode"
    checksum_before = "Record the operator credential file checksum"
    precondition = "Assert the operator credential file starts permissive"
    reapply = "Reapply CodeRabbit CLI role over the operator credential file"
    checksum_after = "Check the operator credential file after the role reapply"

    names = [task.get("name") for task in tasks]
    indexes = [
        names.index(name)
        for name in (fixture, checksum_before, precondition, reapply, checksum_after)
    ]
    assert indexes == sorted(indexes), (
        "the mode-repair case must write the file, checksum it, prove the "
        "fixture starts permissive, reapply the role, then re-checksum it"
    )
    fixture_arguments = task_module(
        find_yaml_task(tasks, fixture), "ansible.builtin.copy"
    )
    assert fixture_arguments.get("mode") == "0644", (
        "the fixture must start with a permissive mode"
    )
    assert fixture_arguments.get("content") == (
        "{{ verify_preserved_auth_content }}\n"
    ), "the fixture must write the preserved content the assertion compares"
    conditions = assert_conditions(
        find_yaml_task(
            tasks, "Assert the credential file mode is repaired without a relogin"
        )
    )
    assert "coderabbit_cli_repaired_auth.stat.mode == '0600'" in conditions, (
        "the role must repair the credential file's mode"
    )
    assert (
        "coderabbit_cli_repaired_auth.stat.checksum == "
        "coderabbit_cli_preserved_auth.stat.checksum" in conditions
    ), "the `creates` guard must leave the operator's credential file untouched"
    precondition_conditions = assert_conditions(find_yaml_task(tasks, precondition))
    assert (
        "coderabbit_cli_preserved_auth.stat.mode == '0644'" in precondition_conditions
    ), (
        "the case must prove the fixture starts permissive, or the repaired "
        "mode could pass without the role doing any repair"
    )


def test_molecule_verify_leaves_no_credential_state_without_an_api_key() -> None:
    """Verify an unset API key creates neither auth directory nor file."""
    tasks = verify_tasks()
    removal = "Remove CodeRabbit auth state for the absent-key case"
    reapply = "Reapply CodeRabbit CLI role without an API key"
    names = [task.get("name") for task in tasks]

    assert names.index(removal) < names.index(reapply), (
        "the absent-key case must clear the credential directory first"
    )
    assert (
        task_module(find_yaml_task(tasks, removal), "ansible.builtin.file").get("state")
        == "absent"
    ), "the absent-key case must remove the whole credential directory"
    assert role_application_vars(tasks)[reapply] == UNAUTHENTICATED_ROLE_VARS, (
        "the absent-key reapplication must pass an empty API key"
    )
    conditions = assert_conditions(
        find_yaml_task(tasks, "Assert the absent key creates no credential state")
    )
    assert "coderabbit_cli_install is changed" in conditions, (
        "the binary must still be installed without an API key"
    )
    assert "not coderabbit_cli_unauthenticated_state.stat.exists" in conditions, (
        "the credential directory must stay absent without an API key"
    )


def _assert_sentinel_shape(block: YamlTask, rescue: list[YamlTask]) -> None:
    """Assert a sentinel block applies the role, fails on success, and rescues."""
    assert [task_module_key(child) for child in block_children(block, "block")] == [
        "ansible.builtin.include_role",
        "ansible.builtin.fail",
    ], (
        f"{block.get('name')!r} must apply the role and then fail if it "
        "unexpectedly succeeded"
    )
    assert len(rescue) == 1, f"{block.get('name')!r} must have one rescue task"


def _expected_failure_for(application: YamlTask, overrides: dict[str, object]) -> str:
    """Return the failure the role application is built to provoke."""
    name = application.get("name")
    variables = overrides.get(name)
    assert isinstance(variables, dict), (
        f"{name!r} must override the role variables so it installs from "
        "its own release root"
    )
    url = variables.get("coderabbit_cli_download_url")
    assert isinstance(url, str) and "{{ verify_" in url, (
        f"{name!r} must install from a fixture release root, not {url!r}"
    )
    release_root = url.removeprefix("file://{{ ").removesuffix(" }}")
    failure = EXPECTED_FAILURE_PLAN.get(release_root)
    assert failure is not None, (
        f"{name!r} installs from {release_root!r}, which no expected failure covers"
    )
    return failure


def _assert_reports_only_its_own_failure(
    name: object, failure: str, reported: list[str], others: set[str]
) -> None:
    """Assert exactly one block reports *failure*, so neither borrows evidence."""
    assert any(failure in condition for condition in reported), (
        f"{name!r} must report its own failure {failure!r}; asserted {reported!r}"
    )
    assert not any(failure in condition for condition in others), (
        f"{failure!r} must identify one release root, not both"
    )


def test_molecule_verify_expected_failures_assert_reported_errors() -> None:
    """Verify each failure block proves its own failure, not the other's."""
    tasks = verify_tasks()
    blocks = failure_blocks(tasks, INSTALL_FAILURE_FRAGMENT)

    assert len(blocks) == 2, (
        "the scenario must cover both installer failure modes, and must not "
        "count the authentication rejection among them"
    )
    for block in blocks:
        _assert_sentinel_shape(block, block_children(block, "rescue"))

    # Each root must be paired with the failure it is built to produce, and the
    # two fragments must stay distinct. Without that disjointness the second
    # block would pass on the first block's message and prove nothing.
    conditions = failed_block_conditions(blocks)
    overrides = role_application_vars(tasks)
    for index, block in enumerate(blocks):
        application = block_children(block, "block")[0]
        failure = _expected_failure_for(application, overrides)
        others = {
            condition
            for position, block_conditions in enumerate(conditions)
            if position != index
            for condition in block_conditions
        }
        _assert_reports_only_its_own_failure(
            application.get("name"), failure, conditions[index], others
        )


def test_molecule_verify_failure_fixtures_are_published_before_use() -> None:
    """Verify the broken release roots exist before the failure blocks use them."""
    tasks = verify_tasks()
    names = [task.get("name") for task in tasks]
    # Each fixture's path argument differs by module: ``ansible.builtin.file``
    # takes ``path`` while ``ansible.builtin.copy`` takes ``dest``, so the
    # table records both the argument name and the value it must hold.
    fixtures = {
        "Create a release root whose archives are absent": (
            "path",
            "{{ verify_broken_release_root }}/latest",
        ),
        "Publish a version whose archive is absent": (
            "dest",
            "{{ verify_broken_release_root }}/latest/VERSION",
        ),
        "Create a release root that publishes a blank version": (
            "path",
            "{{ verify_blank_version_release_root }}/latest",
        ),
        "Publish a blank version in the blank-version release root": (
            "dest",
            "{{ verify_blank_version_release_root }}/latest/VERSION",
        ),
        "Create a home directory for the expected-failure installs": (
            "path",
            "{{ verify_failure_home_dir }}",
        ),
    }

    for name, (argument, path) in fixtures.items():
        task = find_yaml_task(tasks, name)
        module = task_module_key(task)
        arguments = task_module(task, module)
        assert arguments.get(argument) == path, (
            f"{name!r} must pass {argument}={path!r}: {module} cannot publish "
            "the fixture under an unasserted path"
        )

    last_fixture = max(names.index(name) for name in fixtures)
    first_failure_block = min(
        names.index(block.get("name")) for block in sentinel_blocks(tasks)
    )
    assert last_fixture < first_failure_block, (
        "every expected-failure fixture must be published before the first "
        "failure block runs"
    )
    broken_version = task_module_str(
        find_yaml_task(tasks, "Publish a version whose archive is absent"),
        "ansible.builtin.copy",
        "content",
    )
    assert broken_version.startswith("v"), (
        "the broken release root must publish a plausible version, not an empty file"
    )
    # The blank-version root's VERSION must hold nothing but its line ending,
    # which is what makes the installer reach its metadata-rejection branch
    # instead of failing the download the way the broken root does.
    blank_version = "Publish a blank version in the blank-version release root"
    assert (
        task_module_str(
            find_yaml_task(tasks, blank_version), "ansible.builtin.copy", "content"
        )
        == "{{ verify_blank_version_content }}\n"
    ), "the blank-version root must publish a blank version"


def test_molecule_verify_rejects_an_invalid_api_key() -> None:
    """Verify a key the CLI refuses reaches the role's authentication rescue."""
    tasks = verify_tasks()
    blocks = failure_blocks(tasks, AUTH_FAILURE_FRAGMENT)

    assert len(blocks) == 1, (
        "an invalid API key must be covered, and it must be distinguishable "
        "from an absent one: an empty key skips the auth block entirely, so "
        "only a rejected non-empty key exercises the role's rescue"
    )
    block = blocks[0]
    _assert_sentinel_shape(block, block_children(block, "rescue"))

    # The application must pass the rejected credential, not an empty one. An
    # empty key would skip the auth block and the failure would never occur.
    application = block_children(block, "block")[0]
    application_name = application.get("name")
    assert isinstance(application_name, str), "the application must be named"
    assert role_application_vars(tasks)[application_name] == REJECTED_KEY_ROLE_VARS, (
        "the rejected-key case must pass the credential the fixture refuses"
    )
    assert REJECTED_KEY_ROLE_VARS["coderabbit_cli_api_key"] == (
        "{{ verify_rejected_api_key }}"
    ), "the case must pass the rejected key through the play variable"

    # The rescue must name the authentication failure and the CLI's status.
    # Without the status the assertion would also pass for a login that failed
    # for an unrelated reason.
    conditions = failed_block_conditions([block])[0]
    assert any(AUTH_FAILURE_FRAGMENT in condition for condition in conditions), (
        f"the rejected-key rescue must report {AUTH_FAILURE_FRAGMENT!r}; "
        f"asserted {conditions!r}"
    )
    assert any(
        f"rc={REJECTED_KEY_RETURN_CODE}" in condition for condition in conditions
    ), (
        f"the rejected-key rescue must report the CLI's status "
        f"{REJECTED_KEY_RETURN_CODE}, or it proves only that something failed"
    )

    # The fixture binary only rejects the key the scenario passes. If the two
    # drift apart the login succeeds and this case silently becomes a second
    # happy path, so the fixture's copy of the value is pinned too.
    fixture = (VERIFY_PLAYBOOK.parent / "prepare.yml").read_text(encoding="utf-8")
    assert f'rejected_key = "{REJECTED_API_KEY}"' in fixture, (
        f"the fixture binary must reject {REJECTED_API_KEY!r}, the key this "
        "case authenticates with, or the case cannot provoke a failure"
    )
