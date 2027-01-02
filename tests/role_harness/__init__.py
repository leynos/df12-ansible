"""Public pytest role-harness API for collection role tests.

The package re-exports the domain objects implemented in ``runner_models``
together with the harness and its default fixture-collections path implemented
in ``runner``, so tests can depend on ``role_harness`` instead of reaching into
internal modules. Repository fixtures in ``tests/conftest.py`` use this surface
to construct harnesses for fixture collection roles.
"""

from .runner import DEFAULT_COLLECTIONS_PATH, RoleHarness, RoleHarnessConfig
from .runner_models import (
    ArgumentError,
    ArgumentErrorKind,
    FailedRoleResult,
    RoleFailure,
    RoleFailureKind,
    RoleResult,
    RunDiagnostics,
    SuccessfulRoleResult,
)

__all__ = [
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
