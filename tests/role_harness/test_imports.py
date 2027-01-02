"""Import contract tests for the public role harness package.

These tests protect the ``role_harness`` re-export boundary used by repository
fixtures and role behaviour tests. They ensure callers can import the harness
domain types from the package root instead of depending on implementation
details in ``role_harness.runner``.
"""

import dataclasses

import role_harness
from role_harness import (
    DEFAULT_COLLECTIONS_PATH,
    ArgumentError,
    ArgumentErrorKind,
    FailedRoleResult,
    RoleFailure,
    RoleFailureKind,
    RoleHarness,
    RoleHarnessConfig,
    RoleResult,
    RunDiagnostics,
    SuccessfulRoleResult,
)


def test_role_harness_public_api_imports() -> None:
    """The package-local collect gate should fail on broken harness imports."""
    expected_exports = [
        "DEFAULT_COLLECTIONS_PATH",
        "ArgumentError",
        "ArgumentErrorKind",
        "FailedRoleResult",
        "RoleFailure",
        "RoleFailureKind",
        "RoleHarness",
        "RoleHarnessConfig",
        "RoleResult",
        "RunDiagnostics",
        "SuccessfulRoleResult",
    ]
    assert role_harness.__all__ == expected_exports, (
        "role_harness.__all__ should expose the supported public API names"
    )
    assert role_harness.DEFAULT_COLLECTIONS_PATH is DEFAULT_COLLECTIONS_PATH, (
        "role_harness.DEFAULT_COLLECTIONS_PATH should reference the exported path"
    )
    assert role_harness.ArgumentError is ArgumentError, (
        "role_harness.ArgumentError should reference the imported class"
    )
    assert role_harness.ArgumentErrorKind is ArgumentErrorKind, (
        "role_harness.ArgumentErrorKind should reference the imported type alias"
    )
    assert role_harness.FailedRoleResult is FailedRoleResult, (
        "role_harness.FailedRoleResult should reference the imported class"
    )
    assert role_harness.RoleFailure is RoleFailure, (
        "role_harness.RoleFailure should reference the imported class"
    )
    assert role_harness.RoleFailureKind is RoleFailureKind, (
        "role_harness.RoleFailureKind should reference the imported enum"
    )
    assert role_harness.RoleHarness is RoleHarness, (
        "role_harness.RoleHarness should reference the imported class"
    )
    assert role_harness.RoleHarnessConfig is RoleHarnessConfig, (
        "role_harness.RoleHarnessConfig should reference the imported class"
    )
    assert role_harness.RoleResult is RoleResult, (
        "role_harness.RoleResult should reference the imported class"
    )
    assert role_harness.RunDiagnostics is RunDiagnostics, (
        "role_harness.RunDiagnostics should reference the imported class"
    )
    assert role_harness.SuccessfulRoleResult is SuccessfulRoleResult, (
        "role_harness.SuccessfulRoleResult should reference the imported class"
    )
    assert dataclasses.is_dataclass(ArgumentError), (
        "ArgumentError should remain a dataclass"
    )
    assert dataclasses.is_dataclass(RoleHarnessConfig), (
        "RoleHarnessConfig should remain a dataclass"
    )
    assert dataclasses.is_dataclass(RoleResult), "RoleResult should remain a dataclass"
    assert dataclasses.is_dataclass(FailedRoleResult), (
        "FailedRoleResult should remain a dataclass"
    )
    assert dataclasses.is_dataclass(RoleFailure), (
        "RoleFailure should remain a dataclass"
    )
    assert dataclasses.is_dataclass(SuccessfulRoleResult), (
        "SuccessfulRoleResult should remain a dataclass"
    )
    assert tuple(field.name for field in dataclasses.fields(RoleResult)) == (
        "changed_count",
        "ok_count",
        "failed_count",
        "argument_errors",
    ), "RoleResult should expose only stable domain fields"
