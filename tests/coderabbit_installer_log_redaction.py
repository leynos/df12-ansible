r"""Redact volatile fields from captured CodeRabbit installer stderr.

Snapshot tests compare the installer's structured stderr event stream
byte-for-byte. Timestamps, durations, retry counts, and test-specific paths
change between runs, so they are replaced with stable placeholders before the
comparison. The structured-log escaping helper is shared with the installer so
a path containing quotes, backslashes, or line breaks is redacted in the
escaped form the log actually carries.

Examples
--------
>>> redact_structured_logs(  # doctest: +ELLIPSIS
...     "2026-01-01T00:00:00Z stage=install level=info "
...     "duration_ms=5 retry_count=0 message=installed to /tmp/x",
...     replacements={"/tmp/x": "<install_dir>"},
... )
'<timestamp> ... message=installed to <install_dir>\n'
"""

from __future__ import annotations

import re
import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_events import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    escape_log_message,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def _literal_replacements(
    replacements: cabc.Mapping[str, str] | None,
) -> list[tuple[str, str]]:
    """Return raw and escaped literal replacements, longest key first.

    Returns
    -------
    list[tuple[str, str]]
        Replacement pairs covering each key's literal and structured-log
        escaped spellings, ordered so the longest form is applied first.
    """
    ordered: list[tuple[str, str]] = []
    for needle, placeholder in (replacements or {}).items():
        forms = dict.fromkeys((escape_log_message(needle), needle))
        ordered.extend((form, placeholder) for form in forms)
    return sorted(ordered, key=lambda item: len(item[0]), reverse=True)


def redact_structured_logs(
    stderr: str,
    *,
    replacements: cabc.Mapping[str, str] | None = None,
) -> str:
    r"""Return installer observability lines with volatile fields redacted.

    Parameters
    ----------
    stderr
        Raw stderr captured from an installer subprocess.
    replacements
        Literal text, such as a test's temporary install directory, mapped to
        the placeholder that should stand in for it. Both the literal text and
        its structured-log escaped spelling are replaced, so a path containing
        quotes, backslashes, or line breaks is redacted from an escaped
        message. Replacements are applied before the volatile-field patterns,
        longest key first, so a nested path cannot be partly replaced by its
        parent.

    Returns
    -------
    str
        Structured log, telemetry, and trace lines with volatile fields replaced by
        placeholders.

    Notes
    -----
    The redaction replaces ISO 8601 timestamps with `<timestamp>`,
    `duration_ms` values with `<duration_ms>`, and `retry_count` values with
    `<retry_count>`. Callers name any remaining nondeterministic text, such as
    a pytest temporary directory that an error message quotes, through
    `replacements`.

    Examples
    --------
    Replace a test's temporary install directory as well as the timestamp and
    metrics, so the remaining line is stable across runs:

    >>> redact_structured_logs(  # doctest: +ELLIPSIS
    ...     "2026-01-01T00:00:00Z stage=install level=info "
    ...     "duration_ms=5 retry_count=0 message=installed to /tmp/x",
    ...     replacements={"/tmp/x": "<install_dir>"},
    ... )
    '<timestamp> ... message=installed to <install_dir>\n'
    """
    literal_replacements = _literal_replacements(replacements)
    redacted_lines = []
    for line in stderr.splitlines():
        if " stage=" not in line and not line.startswith("trace=installer "):
            continue
        redacted = line
        for needle, placeholder in literal_replacements:
            redacted = redacted.replace(needle, placeholder)
        redacted = re.sub(
            r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z ",
            "<timestamp> ",
            redacted,
        )
        redacted = re.sub(r"duration_ms=\d+", "duration_ms=<duration_ms>", redacted)
        redacted = re.sub(r"retry_count=\d+", "retry_count=<retry_count>", redacted)
        redacted_lines.append(redacted)
    return "\n".join(redacted_lines) + "\n"
