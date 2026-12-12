"""Run df12.buildlimits modules in-process for unit tests.

``conftest.py`` replaces ``AnsibleModule.exit_json`` and ``fail_json`` with
the functions below, which raise instead of ending the interpreter, so a test
can call a module's ``main`` and inspect what it returned.
"""

from __future__ import annotations

import json
import typing as typ

import pytest
from ansible.module_utils import basic
from ansible.module_utils.common.text.converters import to_bytes


class ModuleExitError(Exception):
    """A module called ``exit_json``; the payload is the first argument."""


class ModuleFailError(Exception):
    """A module called ``fail_json``; the payload is the first argument."""


class ModuleWithMain(typ.Protocol):
    """A module that the harness can run."""

    def main(self) -> None:
        """Run the module."""


def exit_json(_module: object, **kwargs: object) -> typ.NoReturn:
    """Raise the module's success payload.

    Raises
    ------
    ModuleExitError
        Always, carrying the payload with ``changed`` defaulted to false.
    """
    kwargs.setdefault("changed", False)
    raise ModuleExitError(kwargs)


def fail_json(_module: object, **kwargs: object) -> typ.NoReturn:
    """Raise the module's failure payload.

    Raises
    ------
    ModuleFailError
        Always, carrying the payload with ``failed`` set.
    """
    kwargs["failed"] = True
    raise ModuleFailError(kwargs)


def _set_module_args(args: dict[str, object]) -> None:
    """Place module arguments where ``AnsibleModule`` reads them."""
    # Ansible reads a module's arguments from these globals in unit tests.
    basic._ANSIBLE_ARGS = to_bytes(json.dumps({"ANSIBLE_MODULE_ARGS": args}))
    basic._ANSIBLE_PROFILE = "legacy"


def run_module(module: ModuleWithMain, args: dict[str, object]) -> dict[str, object]:
    """Run a module that is expected to succeed.

    Returns
    -------
    dict[str, object]
        The module's return values.
    """
    _set_module_args(args)
    with pytest.raises(ModuleExitError) as raised:
        module.main()
    return raised.value.args[0]


def fail_module(module: ModuleWithMain, args: dict[str, object]) -> dict[str, object]:
    """Run a module that is expected to fail.

    Returns
    -------
    dict[str, object]
        The module's failure payload.
    """
    _set_module_args(args)
    with pytest.raises(ModuleFailError) as raised:
        module.main()
    return raised.value.args[0]
