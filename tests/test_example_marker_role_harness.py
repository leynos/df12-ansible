"""Behaviour tests for the fixture collection's example role.

These tests use the public ``role_harness`` pytest fixture to execute
``dev_env_rocky_tests.role_harness.example_marker`` through ansible-runner. The
role is intentionally small, so failures isolate harness behaviour such as
converge, check mode, idempotence, and argument-spec parsing.
"""

import pathlib
import typing as typ

import ansible.release
import pytest
import yaml
from ansible_test_utils import flatten_tasks
from role_harness import (
    DEFAULT_COLLECTIONS_PATH,
    FailedRoleResult,
    RoleFailureKind,
    RoleHarness,
    SuccessfulRoleResult,
)
from role_harness.conftest import assert_role_baseline

type ArgumentKind = typ.Literal["missing", "type", "choices", "other"]
type ArgSpecCase = tuple[dict[str, object], str, ArgumentKind]

FIXTURE_ROLE = (
    DEFAULT_COLLECTIONS_PATH / "dev_env_rocky_tests/role_harness/roles/example_marker"
)


def test_converge_writes_marker_file_under_tmp_path(
    role_harness: RoleHarness,
    tmp_path: pathlib.Path,
) -> None:
    """converge() creates the marker file under tmp_path with the expected content."""
    marker_path = tmp_path / "marker"

    result = role_harness.converge({"example_marker_path": marker_path})

    assert isinstance(result, SuccessfulRoleResult), result
    assert result.changed_count >= 1, result
    assert marker_path.read_text(encoding="utf-8") == (
        "managed by role_harness.example_marker\n"
    ), "Assertion condition failed"


def test_baseline_helper_passes_for_default_inputs(
    role_harness: RoleHarness,
    tmp_path: pathlib.Path,
) -> None:
    """assert_role_baseline passes for the default example_marker role variables."""
    assert_role_baseline(
        role_harness,
        {"example_marker_path": str(tmp_path / "marker")},
    )


def test_check_mode_reports_change_on_empty_home(
    role_harness: RoleHarness,
    tmp_path: pathlib.Path,
) -> None:
    """check() reports a change when the marker file is absent, without creating it."""
    marker_path = tmp_path / "marker"

    result = role_harness.check({"example_marker_path": str(marker_path)})

    assert isinstance(result, SuccessfulRoleResult), result
    assert result.changed_count >= 1, result
    assert not marker_path.exists(), "Assertion condition failed"


def test_install_false_writes_nothing(
    role_harness: RoleHarness,
    tmp_path: pathlib.Path,
) -> None:
    """Setting example_marker_install=False produces zero changes and no file."""
    marker_path = tmp_path / "marker"

    result = role_harness.converge({
        "example_marker_install": False,
        "example_marker_path": str(marker_path),
    })

    assert isinstance(result, SuccessfulRoleResult), result
    assert result.changed_count == 0, result
    assert not marker_path.exists(), "Assertion condition failed"


@pytest.mark.parametrize(
    "arg_spec_case",
    [
        ({}, "example_marker_path", "missing"),
        (
            {
                "example_marker_install": "no-bool",
                "example_marker_path": "{tmp_path}/x",
            },
            "example_marker_install",
            "type",
        ),
    ],
    ids=["missing-required", "wrong-type"],
)
def test_argument_spec_errors_are_rejected(
    role_harness: RoleHarness,
    tmp_path: pathlib.Path,
    arg_spec_case: ArgSpecCase,
) -> None:
    """Verify each parametrised argument-spec case yields a failed domain result.

    Parameters
    ----------
    role_harness
        Harness fixture bound to the example marker role.
    tmp_path
        Temporary directory holding the generated marker path.
    arg_spec_case
        Role variables, variable name and expected error kind to exercise.

    Notes
    -----
    Each case must report the ``EXECUTION`` failure reason rather than a runner
    return code.
    """
    role_vars, variable, kind = arg_spec_case
    formatted_role_vars = {
        key: value.format(tmp_path=tmp_path) if isinstance(value, str) else value
        for key, value in role_vars.items()
    }

    result = role_harness.expect_arg_spec_error(
        formatted_role_vars,
        variable=variable,
        kind=kind,
    )

    assert isinstance(result, FailedRoleResult), result
    assert any(
        reason.kind is RoleFailureKind.EXECUTION for reason in result.failure_reasons
    ), result


def test_example_marker_argument_spec_file_exists_and_parses() -> None:
    """Verify the fixture role exposes its complete argument specification.

    Notes
    -----
    The fixture is the role-harness's stable behavioural target. Its three
    declared options keep the argument-error assertions and generated wrapper
    playbook aligned with the fixture's public role contract.
    """
    spec_path = FIXTURE_ROLE / "meta/argument_specs.yml"
    assert spec_path.exists(), "Assertion condition failed"
    parsed = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    assert set(parsed["argument_specs"]["main"]["options"]) == {
        "example_marker_install",
        "example_marker_path",
        "example_marker_content",
    }, "Assertion condition failed"


def test_example_marker_has_one_task_and_no_handlers() -> None:
    """Verify the fixture has one converging task and no handler indirection.

    Notes
    -----
    A minimal task structure ensures that changed and idempotent task counts
    remain attributable to the role-harness execution contract.
    """
    tasks = yaml.safe_load(
        (FIXTURE_ROLE / "tasks/main.yml").read_text(encoding="utf-8")
    )

    assert len(flatten_tasks(tasks)) == 1, "Assertion condition failed"
    assert not (FIXTURE_ROLE / "handlers").exists(), "Assertion condition failed"


def test_harness_ansible_core_version_pinned() -> None:
    """Verify the role-harness executes against its supported Ansible version.

    Notes
    -----
    The exact version protects fixture parsing and argument-spec diagnostics
    from unreviewed behaviour changes in the underlying Ansible dependency.
    """
    expected_version = "2.18.6"
    observed_version = ansible.release.__version__
    assert observed_version == expected_version, (
        f"expected ansible-core {expected_version}, found {observed_version}"
    )
