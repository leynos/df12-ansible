"""Provide Ansible module execution helpers for df12.packaging unit tests.

The helpers in this module serialize module arguments into Ansible's global
test input slot and replace ``exit_json`` or ``fail_json`` with exceptions that
tests can assert against. The package ``conftest.py`` fixture installs those
helpers on ``AnsibleModule`` so tests can execute packaging modules in-process
without allowing Ansible to terminate the interpreter.
"""

from __future__ import annotations

import functools
import json
import operator
import typing as typ

import pytest
from ansible.module_utils import basic
from ansible.module_utils.common.text.converters import to_bytes

if typ.TYPE_CHECKING:
    import collections.abc as cabc


class AnsibleExitJsonError(Exception):
    """Raised when a module calls exit_json during unit tests."""


class AnsibleFailJsonError(Exception):
    """Raised when a module calls fail_json during unit tests."""


class MissingBinaryModule:
    """Minimal module stub for tests that need an unavailable executable."""

    @staticmethod
    def get_bin_path(value: str, *, required: bool = False) -> None:
        """Report that no executable can be resolved from PATH."""

    @staticmethod
    def fail_json(**kwargs: object) -> None:
        """Raise a captured Ansible-style failure payload.

        Raises
        ------
        AnsibleFailJsonError
            Carrying the failure payload supplied by the module.
        """
        fail_json(**kwargs)


class _ModuleWithMain(typ.Protocol):
    """Protocol for modules executed through the unit-test harness."""

    def main(self) -> None:
        """Run the module entry point under test."""


def set_module_args(args: dict[str, object]) -> None:
    """Serialize arguments into Ansible's global test input slot.

    Parameters
    ----------
    args
        Module arguments to expose through Ansible's test input slot.
    """
    payload = json.dumps({"ANSIBLE_MODULE_ARGS": args})
    basic._ANSIBLE_ARGS = to_bytes(payload)
    basic._ANSIBLE_PROFILE = "legacy"


def _raise_module_result(
    exception_type: type[Exception],
    kwargs: dict[str, object],
    *,
    default_changed: bool = False,
    failed: bool = False,
) -> typ.NoReturn:
    """Apply Ansible's result defaults and raise the selected test exception."""
    if default_changed and "changed" not in kwargs:
        kwargs["changed"] = False
    if failed:
        kwargs["failed"] = True
    raise exception_type(kwargs)


def exit_json(*args: object, **kwargs: object) -> None:
    """Raise an exit exception carrying the module success payload.

    Raises
    ------
    AnsibleExitJsonError
        Carrying the keyword arguments supplied by the module.
    """
    _raise_module_result(AnsibleExitJsonError, kwargs, default_changed=True)


def fail_json(*args: object, **kwargs: object) -> None:
    """Raise a failure exception carrying the module failure payload.

    Raises
    ------
    AnsibleFailJsonError
        Carrying the keyword arguments supplied by the module.
    """
    _raise_module_result(AnsibleFailJsonError, kwargs, failed=True)


def run_module(module: _ModuleWithMain, args: dict[str, object]) -> dict[str, object]:
    """Execute a module in-process and return its success payload.

    Parameters
    ----------
    module
        Module entry point to execute.
    args
        Arguments supplied to the module.

    Returns
    -------
    dict[str, object]
        The payload passed to ``exit_json``.
    """
    set_module_args(args)
    with pytest.raises(AnsibleExitJsonError) as exc:
        module.main()
    return typ.cast("dict[str, object]", exc.value.args[0])


def _assert_relation(
    actual: object,
    expected: object,
    context: str,
    relation: cabc.Callable[[object, object], bool],
) -> None:
    """Raise the shared contract diagnostic when a relation does not hold.

    Raises
    ------
    AssertionError
        If the relation between the actual and expected values does not hold.
    """
    if not relation(actual, expected):
        message = f"{context}: expected {expected!r}, got {actual!r}"
        raise AssertionError(message)


assert_equal = functools.partial(_assert_relation, relation=operator.eq)
assert_equal.__doc__ = """Assert equality and identify the contract on failure.

Parameters
----------
actual
    Value produced by the code under test.
expected
    Value required by the test contract.
context
    Short description used to identify a failed assertion.

Raises
------
AssertionError
    If ``actual`` and ``expected`` are not equal.
"""

assert_is = functools.partial(_assert_relation, relation=operator.is_)
assert_is.__doc__ = """Assert object identity and identify the contract on failure.

Parameters
----------
actual
    Object produced by the code under test.
expected
    Object that ``actual`` must be identical to.
context
    Short description used to identify a failed assertion.

Raises
------
AssertionError
    If ``actual`` is not ``expected``.
"""
