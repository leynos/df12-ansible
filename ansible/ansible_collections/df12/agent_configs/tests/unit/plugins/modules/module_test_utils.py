"""Provide Ansible module execution helpers for agent_configs unit tests.

The helpers in this module serialize module arguments into Ansible's global
test input slot and replace ``exit_json`` or ``fail_json`` with exceptions that
tests can assert against. The package ``conftest.py`` fixture installs those
helpers on ``AnsibleModule`` for in-process module tests, while direct helper
tests can use ``FakeModule`` when constructing a full Ansible module would add
unnecessary setup.
"""

from __future__ import annotations

import contextlib
import dataclasses as dc
import functools
import io
import json
import operator
import typing as typ
from urllib.parse import urlsplit

import pytest
from ansible.module_utils import basic
from ansible.module_utils.common.text.converters import to_bytes

_REAL_EXITS: typ.Final = {
    name: vars(basic.AnsibleModule)[name] for name in ("exit_json", "fail_json")
}
"""The unpatched exits, read at import, before the ``conftest`` fixture runs."""


class AnsibleExitJsonError(Exception):
    """Carry the payload passed to ``exit_json`` during a unit test."""


class AnsibleFailJsonError(Exception):
    """Carry the payload passed to ``fail_json`` during a unit test."""


if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path


class _ModuleEntryPoint(typ.Protocol):
    """Structural protocol for Ansible module modules used by tests."""

    def main(self) -> None:
        """Run the module entrypoint."""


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
    """Raise the captured successful module result instead of exiting.

    Raises
    ------
    AnsibleExitJsonError
        Carrying the keyword arguments supplied by the module.
    """
    _raise_module_result(AnsibleExitJsonError, kwargs, default_changed=True)


def fail_json(*args: object, **kwargs: object) -> None:
    """Raise the captured failed module result instead of exiting.

    Raises
    ------
    AnsibleFailJsonError
        Carrying the keyword arguments supplied by the module.
    """
    _raise_module_result(AnsibleFailJsonError, kwargs, failed=True)


# Per-instance monkeypatches model AnsibleModule methods added by consumers.
# See site issue 281.
# pylint: disable-next=unknown-option-value;reason=DF12-only-rule-see-issue-281
# pylint: disable-next=prefer-slots-for-dataclass;reason=Dynamic-instance-monkeypatch-targets
@dc.dataclass
class FakeModule:
    """Minimal AnsibleModule replacement for direct helper tests."""

    check_mode: bool = False
    params: dict[str, object] | None = None

    @staticmethod
    def fail_json(**kwargs: object) -> None:
        """Raise the captured helper failure result.

        Raises
        ------
        AnsibleFailJsonError
            Carrying the failure payload.
        """
        fail_json(**kwargs)


def run_module(module: _ModuleEntryPoint, args: dict[str, object]) -> dict[str, object]:
    """Run an Ansible module in-process and return its exit payload.

    Parameters
    ----------
    module
        Module entry point to execute.
    args
        Arguments supplied to the Ansible module.

    Returns
    -------
    dict[str, object]
        The payload passed to ``exit_json``.
    """
    set_module_args(args)
    with pytest.raises(AnsibleExitJsonError) as exc:
        module.main()
    return typ.cast("dict[str, object]", exc.value.args[0])


def run_module_to_its_output(
    module: _ModuleEntryPoint, args: dict[str, object]
) -> dict[str, object]:
    """Run a module in-process through Ansible's real exits and read its output.

    ``run_module`` replaces ``exit_json``, which is also the method that applies
    ``no_log`` redaction and rebuilds each container of the result. Tests of
    what a caller receives use this helper instead.

    Parameters
    ----------
    module
        Module entry point to execute.
    args
        Arguments supplied to the Ansible module.

    Returns
    -------
    dict[str, object]
        The JSON document Ansible printed, for a success or a failure.
    """
    set_module_args(args)
    captured = io.StringIO()
    with pytest.MonkeyPatch.context() as patch:
        for name, method in _REAL_EXITS.items():
            patch.setattr(basic.AnsibleModule, name, method)
        with contextlib.redirect_stdout(captured), pytest.raises(SystemExit):
            module.main()
    return typ.cast("dict[str, object]", json.loads(captured.getvalue()))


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


def assert_module_fails(
    module: _ModuleEntryPoint, args: dict[str, object], message: str
) -> dict[str, object]:
    """Assert that a module fails with a message containing ``message``.

    Parameters
    ----------
    module
        Module entry point to execute.
    args
        Arguments supplied to the Ansible module.
    message
        Text required in the failure message.

    Returns
    -------
    dict[str, object]
        The complete failure payload, so callers can assert on additional
        result fields such as ``rc``.

    Raises
    ------
    AssertionError
        If the failure payload does not contain the requested message.
    """
    set_module_args(args)
    with pytest.raises(AnsibleFailJsonError) as exc:
        module.main()
    payload = typ.cast("dict[str, object]", exc.value.args[0])
    actual_message = str(payload["msg"])
    assert message in actual_message, (
        f"expected failure message to contain {message!r}, got {actual_message!r}"
    )
    return payload


def _redact_module_result(
    result: dict[str, object], tmp_path: Path
) -> dict[str, object]:
    """Redact temporary paths and URLs before snapshotting.

    Returns
    -------
    dict[str, object]
        A copy of ``result`` with environment-specific values replaced.
    """
    return typ.cast("dict[str, object]", _redact_snapshot_value(result, str(tmp_path)))


def _redact_snapshot_value(
    value: object, temporary_path: str, field_name: str = "value"
) -> object:
    """Recursively redact a module result value for snapshotting.

    Returns
    -------
    object
        The redacted value, preserving its original container shape.
    """
    match value:
        case str():
            return _redact_snapshot_string(value, temporary_path, field_name)
        case dict():
            return {
                key: _redact_snapshot_value(item, temporary_path, str(key))
                for key, item in value.items()
            }
        case list():
            return [
                _redact_snapshot_value(item, temporary_path, field_name)
                for item in value
            ]
        case _:
            return value


def _redact_snapshot_string(value: str, temporary_path: str, field_name: str) -> str:
    """Redact environment-specific segments of a snapshot string.

    Returns
    -------
    str
        The value with temporary paths or URLs replaced by stable markers.
    """
    if value == temporary_path or value.startswith(f"{temporary_path}/"):
        suffix = value.removeprefix(temporary_path).lstrip("/")
        return f"<TMP:{suffix or 'root'}>"
    if value.startswith(("http://", "https://")):
        parsed_url = urlsplit(value)
        port = f"|{parsed_url.port}" if parsed_url.port else ""
        path = parsed_url.path.strip("/").replace("/", "|") or "root"
        return (
            f"<URL:{field_name}|{parsed_url.scheme}|{parsed_url.hostname}{port}|{path}>"
        )
    return value


def assert_idempotent_then_absent(
    module: _ModuleEntryPoint,
    rerun_args: dict[str, object],
    absent_args: dict[str, object],
) -> dict[str, object]:
    """Assert a present rerun is idempotent, then assert an absent run removes it.

    Parameters
    ----------
    module
        Ansible module entry point under test.
    rerun_args
        Arguments used to rerun the module against its prior present state;
        the rerun must report ``changed=False``.
    absent_args
        Arguments used to run the module with ``state=absent``; the run must
        report ``changed=True``.

    Returns
    -------
    dict[str, object]
        The result payload from the absent run, for callers that need to
        make further assertions against it.

    Raises
    ------
    AssertionError
        If either module run does not report the expected state transition.
    """
    rerun_result = run_module(module, rerun_args)
    assert rerun_result["changed"] is False, (
        "expected idempotent rerun to report changed=False, "
        f"got {rerun_result['changed']!r}"
    )

    absent = run_module(module, absent_args)
    assert absent["changed"] is True, (
        f"expected absent result['changed'] to be True, got {absent['changed']!r}"
    )
    return absent
