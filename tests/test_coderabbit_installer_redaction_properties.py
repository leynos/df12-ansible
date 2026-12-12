"""Property tests for the installer structured-log redaction helper.

``redact_structured_logs()`` must make installer stderr stable for snapshots
without letting caller-supplied literal text, such as a pytest temporary
directory, survive into a committed ``.ambr`` file. These properties cover
arbitrary replacement maps, including nested keys whose longer form must win,
and require the redaction to be idempotent.
"""

from __future__ import annotations

import string
import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_events import (
    escape_log_message,
)
from coderabbit_installer_log_redaction import redact_structured_logs
from hypothesis import given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from hypothesis.strategies import DrawFn

# Keys begin with a separator and avoid structured-log syntax, so a generated
# key cannot collide with a fixed field or with a generated placeholder.
_KEY_BODY = st.text(
    alphabet=string.ascii_letters + string.digits + "._-",
    min_size=1,
    max_size=12,
)
_KEYS = _KEY_BODY.map(lambda body: f"/{body}")
_STRUCTURED_PREFIX = (
    "2026-01-01T00:00:00Z stage=install level=info duration_ms=5 retry_count=0 message="
)
_LINE_SEPARATORS = (" ", ", ", "|", "/")


class ReplacementCase(typ.NamedTuple):
    """Generated redaction inputs and the nested keys they must preserve."""

    stderr: str
    replacements: dict[str, str]
    parent: str
    child: str


@st.composite
def replacement_cases(draw: DrawFn) -> ReplacementCase:
    """Return a structured line and a replacement map that may nest.

    Parameters
    ----------
    draw
        Hypothesis draw function supplied by the composite strategy.

    Returns
    -------
    ReplacementCase
        The generated line, its replacement map, and the nested key pair the
        map must resolve longest key first.
    """
    parent = draw(_KEYS)
    child = f"{parent}/{draw(_KEY_BODY)}"
    extra_keys = draw(st.lists(_KEYS, min_size=0, max_size=3))
    ordered_keys = list(dict.fromkeys([parent, child, *extra_keys]))
    items = [(key, f"<K{index}>") for index, key in enumerate(ordered_keys)]
    replacements = dict(draw(st.permutations(items)))
    line_order = draw(st.permutations(list(replacements)))
    separator = draw(st.sampled_from(_LINE_SEPARATORS))
    stderr = _STRUCTURED_PREFIX + separator.join(line_order) + "\n"
    return ReplacementCase(stderr, replacements, parent, child)


@settings(max_examples=50)
@given(case=replacement_cases())
def test_replacement_keys_never_survive_redaction(case: ReplacementCase) -> None:
    """Every caller-supplied literal must be replaced in the retained line."""
    redacted = redact_structured_logs(case.stderr, replacements=case.replacements)

    for key in case.replacements:
        assert key not in redacted, (
            f"replacement key {key!r} survived redaction: {redacted!r}"
        )
    for placeholder in case.replacements.values():
        assert placeholder in redacted, (
            f"placeholder {placeholder!r} missing from {redacted!r}"
        )
    assert redacted.startswith("<timestamp> stage=install"), (
        f"structured line was not retained with a redacted timestamp: {redacted!r}"
    )


@settings(max_examples=50)
@given(case=replacement_cases())
def test_nested_replacement_key_wins_over_its_parent(case: ReplacementCase) -> None:
    """A nested key must be replaced whole rather than split by its parent."""
    redacted = redact_structured_logs(case.stderr, replacements=case.replacements)

    assert case.child not in redacted, (
        f"nested key {case.child!r} survived redaction: {redacted!r}"
    )
    assert case.replacements[case.child] in redacted, (
        f"parent {case.parent!r} split the nested key in {redacted!r}"
    )


@settings(max_examples=50)
@given(case=replacement_cases())
def test_redaction_is_idempotent(case: ReplacementCase) -> None:
    """Reapplying the same redaction to its own output must change nothing."""
    once = redact_structured_logs(case.stderr, replacements=case.replacements)
    twice = redact_structured_logs(once, replacements=case.replacements)

    assert twice == once, f"redaction is not idempotent: {once!r} != {twice!r}"


@settings(max_examples=50)
@given(
    body=st.text(
        alphabet=string.ascii_letters + string.digits + '._-\\"\n\r',
        min_size=1,
        max_size=8,
    )
)
def test_escaped_replacement_key_is_redacted(body: str) -> None:
    """A path escaped into the log must be redacted in its escaped form."""
    key = f"/{body}"
    escaped_key = escape_log_message(key)
    stderr = f'{_STRUCTURED_PREFIX}"{escaped_key}"\n'

    redacted = redact_structured_logs(stderr, replacements={key: "<special>"})

    assert escaped_key not in redacted, (
        f"escaped key {escaped_key!r} survived redaction: {redacted!r}"
    )
    assert key not in redacted, f"raw key {key!r} survived redaction: {redacted!r}"
    assert "<special>" in redacted, (
        f"escaped key {escaped_key!r} was not replaced: {redacted!r}"
    )
