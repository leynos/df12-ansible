"""Tests for the shared subcommand dispatcher."""

from __future__ import annotations

import argparse
import collections.abc as cabc

import pytest
from ci_subcommand import dispatch_subcommand


class SamplerError(RuntimeError):
    """Stand in for a script's own domain error."""


class PullError(RuntimeError):
    """Stand in for a second script's own domain error."""


def _parse(
    handler: cabc.Callable[[argparse.Namespace], int],
) -> cabc.Callable[[], argparse.Namespace]:
    """Return a parser yielding a namespace that dispatches to *handler*."""
    return lambda: argparse.Namespace(handler=handler)


def _raise(error: Exception) -> cabc.Callable[[argparse.Namespace], int]:
    """Return a handler that raises *error* when the dispatcher runs it."""

    def handler(_arguments: argparse.Namespace) -> int:
        """Raise *error*, standing in for a script's own failure."""
        raise error

    return handler


class TestDispatchSubcommand:
    """The one rule both CI helper scripts share for their failures."""

    def test_returns_the_handlers_status(self) -> None:
        """A successful handler's status is the process status."""
        status = dispatch_subcommand(
            _parse(lambda _arguments: 0),
            errors=SamplerError,
            label="resource sampler",
        )
        assert status == 0, "A handler's own exit status must be returned unchanged."

    def test_a_nonzero_handler_status_passes_through(self) -> None:
        """The dispatcher reports what the handler decided, not a fixed success."""
        status = dispatch_subcommand(
            _parse(lambda _arguments: 3),
            errors=SamplerError,
            label="resource sampler",
        )
        assert status == 3, "A handler's non-zero status must pass through."

    def test_reports_a_domain_error_as_one_labelled_line(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A domain error becomes status 1 and one labelled diagnostic.

        A traceback would bury the actionable message in a workflow step, so
        the rule is that the message goes to standard error under the script's
        label rather than the exception escaping.
        """
        status = dispatch_subcommand(
            _parse(_raise(SamplerError("samples file is empty"))),
            errors=SamplerError,
            label="resource sampler",
        )

        assert status == 1, "A domain error must exit 1."
        assert capsys.readouterr().err == "resource sampler: samples file is empty\n", (
            "The diagnostic must be the label and the error, and nothing else."
        )

    def test_an_error_outside_the_declared_types_propagates(self) -> None:
        """Only the declared domain errors are reported, not every exception.

        Letting an undeclared exception escape is what keeps a genuine defect
        visible as a traceback instead of as a one-line report of a domain
        failure.
        """
        with pytest.raises(PullError, match="registry refused the pull"):
            dispatch_subcommand(
                _parse(_raise(PullError("registry refused the pull"))),
                errors=SamplerError,
                label="resource sampler",
            )

    def test_a_tuple_of_errors_is_caught(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The multi-error form covers a script that reports several failures."""
        status = dispatch_subcommand(
            _parse(_raise(PullError("store is full"))),
            errors=(SamplerError, PullError),
            label="error",
        )

        assert status == 1, "Any declared domain error must exit 1."
        assert capsys.readouterr().err == "error: store is full\n", (
            "The later member of the tuple must be reported too."
        )

    def test_parses_before_dispatching(self) -> None:
        """The parser runs first, and exactly once.

        A parser is what handles ``--help`` and reports a bad argument, so it
        has to run before a handler is handed a namespace; running it more than
        once would report the same problem twice.
        """
        calls: list[str] = []

        def parse_arguments() -> argparse.Namespace:
            """Record that the parser ran, then return a no-op namespace."""
            calls.append("parse")
            return argparse.Namespace(handler=lambda _arguments: 0)

        dispatch_subcommand(
            parse_arguments,
            errors=SamplerError,
            label="resource sampler",
        )

        assert calls == ["parse"], "The parser must be invoked exactly once."
