"""Subcommand dispatch shared by the CI helper scripts.

``ci_image_store.py`` and ``ci_resource_sampler.py`` both present a small
subcommand interface, and both must turn a domain failure into one diagnostic
line on standard error plus exit status 1 rather than an unhandled traceback.
The rule is identical in both; only the exception tuple and the message prefix
differ, so it lives here rather than being written out once per script.
"""

from __future__ import annotations

import sys
import typing as typ

if typ.TYPE_CHECKING:
    import argparse
    import collections.abc as cabc

__all__ = ["dispatch_subcommand"]

Errors = type[Exception] | tuple[type[Exception], ...]
"""Catchable domain errors, in the form ``except`` accepts."""


def dispatch_subcommand(
    parse_arguments: cabc.Callable[[], argparse.Namespace],
    *,
    errors: Errors,
    label: str,
) -> int:
    """Parse one invocation, run its handler, and report a failure as status 1.

    The handler is selected by ``set_defaults(handler=...)`` when the parser is
    built, so dispatching is a single call. A domain error is reported as one
    labelled line rather than a traceback, because these scripts run inside a
    workflow step where a stack trace buries the actionable message.

    Parameters
    ----------
    parse_arguments
        Zero-argument callable returning the parsed invocation. It is a
        callable rather than a namespace so the parser is built -- and the
        caller's own ``--help`` handled -- before anything is dispatched.
    errors
        The exception type or types that name a reportable failure.
    label
        Prefix naming the failing script in the diagnostic line.

    Returns
    -------
    int
        The handler's process exit status, or 1 when a domain error was
        reported.

    Examples
    --------
    >>> import argparse
    >>> def _parse() -> argparse.Namespace:
    ...     return argparse.Namespace(handler=lambda arguments: 0)
    >>> dispatch_subcommand(_parse, errors=ValueError, label="example")
    0
    """
    arguments = parse_arguments()
    try:
        return typ.cast("int", arguments.handler(arguments))
    except errors as error:
        print(f"{label}: {error}", file=sys.stderr)
        return 1
