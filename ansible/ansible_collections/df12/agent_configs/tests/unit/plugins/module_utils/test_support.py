"""Shared helper classes and assertions for the module-utility unit tests.

This module holds importable testing infrastructure — fake module objects
and assertion helpers — kept out of ``conftest.py`` so that file holds
only pytest fixtures. Import the helpers from here; the ``fake_module``
and ``settings_path`` fixtures are provided by ``conftest.py``.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc


class ModuleFailureError(Exception):
    """Raised when a fake module reports fail_json."""


@dc.dataclass(slots=True)
class FakeModule:
    """Minimal module object for exercising module utility functions."""

    check_mode: bool = False
    params: dict[str, object] = dc.field(default_factory=dict)

    @staticmethod
    def fail_json(**kwargs: object) -> None:
        """Raise the captured module failure payload."""
        kwargs["failed"] = True
        raise ModuleFailureError(kwargs)


@dc.dataclass(slots=True)
class RecordingModule:
    """Fake module that captures ``log`` output and ``fail_json`` payloads."""

    check_mode: bool = False
    logs: list[str] = dc.field(default_factory=list)
    log: cabc.Callable[[str], None] = dc.field(init=False, repr=False)

    def __post_init__(self) -> None:
        """Bind the recording method to the owned log list."""
        self.log = self.logs.append

    @staticmethod
    def fail_json(**kwargs: object) -> None:
        """Raise the captured module failure payload."""
        kwargs["failed"] = True
        raise ModuleFailureError(kwargs)


def assert_equal(actual: object, expected: object, context: str) -> None:
    """Assert equality with a contextual failure message.

    Parameters
    ----------
    actual
        Value produced by the code under test.
    expected
        Value required by the test contract.
    context
        Short description used to identify a failed assertion.
    """
    assert actual == expected, f"{context}: expected {expected!r}, got {actual!r}"


def assert_is(actual: object, expected: object, context: str) -> None:
    """Assert identity with a contextual failure message.

    Parameters
    ----------
    actual
        Object produced by the code under test.
    expected
        Object that ``actual`` must be identical to.
    context
        Short description used to identify a failed assertion.
    """
    assert actual is expected, f"{context}: expected {expected!r}, got {actual!r}"
