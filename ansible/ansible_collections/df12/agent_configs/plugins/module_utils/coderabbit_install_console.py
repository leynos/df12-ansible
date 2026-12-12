"""Print operator-facing installer status lines to stderr.

``coderabbit_install_logging`` writes the machine-readable event stream; this
module writes the human-readable one. The two have different audiences and
different contracts, so they are kept apart: a status line is decoration over
work the caller has already done, carrying no metrics and enforcing no
vocabulary, while an event is a bounded record that snapshot tests pin
byte-for-byte.

Colour is applied only when the caller asks for it, so a ``NO_COLOR`` run
writes the same words without the escapes.
"""

from __future__ import annotations

import sys


def _color(text: str, code: str, *, use_colour: bool) -> str:
    """Return coloured text when colour output is enabled."""  # ruff: ignore[docstring-missing-returns] - Internal helper has a concise local contract.
    return f"\033[{code}m{text}\033[0m" if use_colour else text


def _print_level(
    label: str,
    message: str,
    color_code: str | None = None,
    *,
    use_colour: bool = True,
) -> None:
    """Format and print a bracketed status line to stderr."""
    line = f"[{label}] {message}"
    if color_code is not None:
        line = _color(line, color_code, use_colour=use_colour)
    print(line, file=sys.stderr)


def print_logo_art(*, use_colour: bool = True) -> None:
    """Print the CodeRabbit installer banner."""
    logo = r"""
            ____          _      ____       _     _     _ _
           / ___|___   __| | ___|  _ \ __ _| |__ | |__ (_) |_
          | |   / _ \ / _` |/ _ \ |_) / _` | '_ \| '_ \| | __|
          | |__| (_) | (_| |  __/  _ < (_| | |_) | |_) | | |_
           \____\___/ \__,_|\___|_| \_\__,_|_.__/|_.__/|_|\__|
"""
    print(_color(logo, "38;5;208", use_colour=use_colour), file=sys.stderr)


def print_status(message: str) -> None:
    """Print a human-readable status line."""
    _print_level("INFO", message)


def print_success(message: str) -> None:
    """Print a human-readable success line."""
    _print_level("SUCCESS", message)


def print_warning(message: str) -> None:
    """Print a human-readable warning line."""
    _print_level("WARNING", message)


def print_error(message: str, *, use_colour: bool = True) -> None:
    """Print a human-readable error line."""
    _print_level("ERROR", message, "0;31", use_colour=use_colour)
