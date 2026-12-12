"""Assertions and constants shared by role harness behaviour tests.

This module keeps example-role baseline checks close to the fixture collection
while the root ``tests/conftest.py`` exposes the public ``role_harness`` pytest
fixture. Tests for ``dev_env_rocky_tests.role_harness.example_marker`` import
these helpers to assert converge, idempotence, and check-mode contracts.
"""

import collections.abc as cabc

from .runner import RoleHarness
from .runner_models import RoleResult

EXAMPLE_MARKER_ROLE = "dev_env_rocky_tests.role_harness.example_marker"


def _assert_phase_result(
    result: RoleResult,
    changed_predicate: cabc.Callable[[int], bool],
) -> None:
    """Assert that a single harness phase result meets the given criteria.

    Raises
    ------
    AssertionError
        If the result is unsuccessful, has a non-zero return code, or its
        changed-task count does not satisfy ``changed_predicate``.
    """
    if not result.is_successful():
        raise AssertionError(result)
    if not changed_predicate(result.changed_count):
        raise AssertionError(result)


def assert_role_baseline(
    harness: RoleHarness,
    role_vars: dict[str, object],
) -> None:
    """Assert the canonical converge, idempotence, and check-mode behaviour."""
    _assert_phase_result(harness.converge(role_vars), lambda n: n >= 1)
    _assert_phase_result(harness.idempotence(role_vars), lambda n: n == 0)
    _assert_phase_result(harness.check(role_vars), lambda n: n == 0)
