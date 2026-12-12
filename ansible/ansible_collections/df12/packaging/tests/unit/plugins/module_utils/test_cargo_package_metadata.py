"""Protect standard exception behaviour for failed Cargo metadata queries."""

from __future__ import annotations

import contextlib
import typing as typ

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    cargo_package_metadata as metadata,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


@contextlib.contextmanager
def _query_context() -> cabc.Iterator[None]:
    """Exercise the standard-library exception re-raising boundary."""
    yield


def test_query_error_survives_context_manager_reraising() -> None:
    """Traceback restoration must preserve the original query exception."""
    error = metadata.InstalledPackageQueryError(
        rc=37,
        stdout="query output",
        stderr="query failure",
        cmd=["cargo", "install", "--list"],
    )
    with pytest.raises(metadata.InstalledPackageQueryError) as caught:
        with _query_context():
            raise error
    assert caught.value is error, "Context managers must preserve the query failure"


def test_query_error_supports_exception_notes() -> None:
    """Query failures must accept standard exception diagnostic notes."""
    error = metadata.InstalledPackageQueryError(
        rc=37, stdout="out", stderr="err", cmd=["cargo"]
    )
    error.add_note("Failure occurred while listing installed packages")
    assert error.__notes__ == ["Failure occurred while listing installed packages"], (
        "Standard exception notes must remain available"
    )


def test_query_error_initializes_message_and_retains_diagnostics() -> None:
    """Keyword construction must retain both a useful message and command evidence."""
    error = metadata.InstalledPackageQueryError(
        rc=37, stdout="out", stderr="err", cmd=["cargo"]
    )
    assert error.args == ("Failed to query installed Cargo packages",), (
        "The base exception must receive the stable failure message"
    )
    assert str(error) == "Failed to query installed Cargo packages", (
        "String conversion must describe the query failure"
    )
    assert (error.rc, error.stdout, error.stderr, error.cmd) == (
        37,
        "out",
        "err",
        ["cargo"],
    ), "Structured diagnostics must remain unchanged"
