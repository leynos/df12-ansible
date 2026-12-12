"""Unit and property tests for the Weave attribute cleanup planner.

The planner is pure, so its contract is stated here as bytes: which lines are
removed, which bytes survive, how duplicates and terminators behave, and what
the removable-extension predicate means. Expected values are written as
literal bytes rather than derived from the planner, so the tests remain an
independent oracle for the module that consumes it.
"""

from __future__ import annotations

import dataclasses

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    weave_attributes,
)
from hypothesis import given, settings
from hypothesis import strategies as st

_ACTIVATION_SUFFIX = b" merge=weave"
_LF = b"\n"
_CRLF = b"\r\n"

_LINE_POOL = (
    b"*.txt text eol=lf",
    b"*.bin binary",
    b"# *.js merge=weave",
    b"*.js merge=weave-extra",
    b"src/*.js merge=weave",
    b"*.js text",
    b"  *.js merge=weave",
    b"*.js merge=weave  ",
    b"*.rs merge=weave",
    b"*.ts merge=weave",
    b"*.md merge=weave",
    b"",
)

_EXTENSION = st.text(
    alphabet=st.characters(
        whitelist_categories=("Ll", "Nd"), whitelist_characters="_-+."
    ),
    min_size=1,
    max_size=8,
)
_LINE = st.sampled_from(_LINE_POOL)
_ACTIVATION = _EXTENSION.map(lambda extension: f"*.{extension} merge=weave".encode())
_BODY_LINE = st.one_of(_LINE, _ACTIVATION)
_TERMINATOR = st.sampled_from((_LF, _CRLF))
_FILE_LINE = st.tuples(_BODY_LINE, _TERMINATOR)


def _activation(extension: str, terminator: bytes = _LF) -> bytes:
    """Return one exact activation line for *extension*."""
    return b"*." + extension.encode() + _ACTIVATION_SUFFIX + terminator


def _strip_terminator(line: bytes) -> bytes:
    """Return a line's text without its LF or CRLF terminator."""
    if line.endswith(_CRLF):
        return line[: -len(_CRLF)]
    if line.endswith(_LF):
        return line[: -len(_LF)]
    return line


@pytest.mark.parametrize(
    ("historical", "enrolled", "refused", "expected"),
    [
        pytest.param(["ts"], ["ts"], [], (), id="enrolled-is-kept"),
        pytest.param(["js"], [], [], ("js",), id="unenrolled-is-removable"),
        pytest.param(["md"], ["md"], ["md"], ("md",), id="refused-beats-enrolled"),
        pytest.param(["md"], [], ["md"], ("md",), id="refused-alone-is-removable"),
        pytest.param(
            ["ts", "js", "md"],
            ["ts"],
            ["md"],
            ("js", "md"),
            id="historical-order-is-preserved",
        ),
        pytest.param(
            ["js", "ts", "js", "go", "ts"],
            ["ts"],
            [],
            ("js", "go"),
            id="duplicates-collapse-to-first-occurrence",
        ),
        pytest.param(["JS"], ["js"], [], ("JS",), id="matching-is-case-sensitive"),
        pytest.param([], ["ts"], ["md"], (), id="empty-historical"),
    ],
)
def test_removable_extensions_follow_the_legacy_predicate(
    historical: list[str],
    enrolled: list[str],
    refused: list[str],
    expected: tuple[str, ...],
) -> None:
    """The removable set is ordered, deduplicated, and policy-free."""
    assert weave_attributes.removable_extensions(historical, enrolled, refused) == (
        expected
    ), f"unexpected removable set for historical={historical} enrolled={enrolled}"


@pytest.mark.parametrize(
    "extension",
    [
        pytest.param("", id="empty"),
        pytest.param("js merge=weave", id="whole-line"),
        pytest.param("*.js", id="includes-pattern"),
        pytest.param("src/*.js", id="includes-path"),
        pytest.param("js\nrs", id="embedded-newline"),
        pytest.param("ü", id="non-ascii"),
    ],
)
def test_historical_validation_rejects_non_bare_extensions(
    extension: str,
) -> None:
    """Only a bare ASCII extension may become a literal activation line."""
    with pytest.raises(ValueError, match="must be a bare file extension"):
        weave_attributes.validate_historical_extensions([extension])


@pytest.mark.parametrize(
    ("content", "removable", "expected"),
    [
        pytest.param(
            b"*.js merge=weave\n*.rs merge=weave\n",
            ["js"],
            b"*.rs merge=weave\n",
            id="exact-line-only",
        ),
        pytest.param(
            b"# operator\n*.js merge=weave\n*.rs merge=weave\n",
            ["js"],
            b"# operator\n*.rs merge=weave\n",
            id="comments-survive",
        ),
        pytest.param(
            b"*.js merge=weave\n*.js merge=weave\n*.js merge=weave\n",
            ["js"],
            b"",
            id="every-duplicate-is-removed",
        ),
        pytest.param(
            b"*.txt text\r\n*.js merge=weave\r\n*.rs merge=weave\r\n",
            ["js"],
            b"*.txt text\r\n*.rs merge=weave\r\n",
            id="crlf-activation-is-removed-and-crlf-survives",
        ),
        pytest.param(
            b"*.txt text\n*.js merge=weave",
            ["js"],
            b"*.txt text\n",
            id="activation-at-eof-without-newline-is-removed",
        ),
        pytest.param(
            b"*.txt text\n*.rs merge=weave\n*.js merge=weave",
            ["js"],
            b"*.txt text\n*.rs merge=weave\n",
            id="outer-final-newline-shape-is-preserved",
        ),
        pytest.param(
            b"*.js merge=weave-extra\nsrc/*.js merge=weave\n# *.js merge=weave\n"
            b"*.js text\n  *.js merge=weave\n*.js merge=weave  \n",
            ["js"],
            b"*.js merge=weave-extra\nsrc/*.js merge=weave\n# *.js merge=weave\n"
            b"*.js text\n  *.js merge=weave\n*.js merge=weave  \n",
            id="near-matches-survive",
        ),
        pytest.param(b"", ["js"], b"", id="empty-file"),
        pytest.param(b"\n", ["js"], b"\n", id="only-newline"),
        pytest.param(
            b"*.js merge=weave\n\xff\xfe\x00tail",
            ["js"],
            b"\xff\xfe\x00tail",
            id="invalid-utf8-is-ordinary-bytes",
        ),
        pytest.param(
            b"*.ts merge=weave\n*.js merge=weave\n",
            [],
            b"*.ts merge=weave\n*.js merge=weave\n",
            id="empty-removable-set",
        ),
    ],
)
def test_plan_cleanup_removes_only_exact_obsolete_lines(
    content: bytes, removable: list[str], expected: bytes
) -> None:
    """Every non-matching byte survives; every matching duplicate goes."""
    plan = weave_attributes.plan_cleanup(content, removable)

    assert plan.before == content, "the plan must retain the bytes it read"
    assert plan.after == expected, (
        f"expected {expected!r} after removing {removable!r}, got {plan.after!r}"
    )
    assert plan.changed == (expected != content), "changed must mean the bytes differ"


def test_plan_cleanup_attributes_removed_lines_in_file_order() -> None:
    """Removed lines and extensions describe what was actually found."""
    content = (
        b"*.rs merge=weave\n*.go merge=weave\n*.rs merge=weave\n*.ts merge=weave\n"
    )

    plan = weave_attributes.plan_cleanup(content, ["go", "rs"])

    assert plan.removed_lines == (
        b"*.rs merge=weave\n",
        b"*.go merge=weave\n",
        b"*.rs merge=weave\n",
    ), "removed lines must keep file order and duplicates"
    assert plan.removed_extensions == ("go", "rs"), (
        "extensions must be attributed in removable order, not file order"
    )
    assert plan.removable_extensions == ("go", "rs"), (
        "the plan must retain the removable set it was given"
    )


@settings(max_examples=60, deadline=None)
@given(
    lines=st.lists(_FILE_LINE, max_size=20),
    removable=st.lists(_EXTENSION, max_size=6),
)
def test_plan_cleanup_is_an_exact_filter(
    lines: list[tuple[bytes, bytes]], removable: list[str]
) -> None:
    """Generated files lose exactly the activation lines in the removable set."""
    content = b"".join(line + terminator for line, terminator in lines)
    expected_forms = {
        _strip_terminator(_activation(extension)) for extension in removable
    }
    retained = [
        body + terminator for body, terminator in lines if body not in expected_forms
    ]

    plan = weave_attributes.plan_cleanup(content, removable)

    removed_text = [_strip_terminator(line) for line in plan.removed_lines]
    assert all(text in expected_forms for text in removed_text), (
        f"a non-removable line was removed: {removed_text!r}"
    )
    assert plan.after == b"".join(retained), (
        "the surviving bytes must be exactly the retained lines, in order and "
        f"with their own terminators: {plan.after!r}"
    )


@settings(max_examples=60, deadline=None)
@given(
    lines=st.lists(_FILE_LINE, max_size=20),
    removable=st.lists(_EXTENSION, max_size=6),
)
def test_plan_cleanup_is_idempotent_and_stable(
    lines: list[tuple[bytes, bytes]], removable: list[str]
) -> None:
    """A cleaned file is unchanged by a second pass with the same vector."""
    content = b"".join(line + terminator for line, terminator in lines)

    first = weave_attributes.plan_cleanup(content, removable)
    second = weave_attributes.plan_cleanup(first.after, removable)
    reordered = weave_attributes.plan_cleanup(content, list(reversed(removable)))

    assert second.changed is False, "cleaned content must not change again"
    assert second.after == first.after, "a second pass must be a no-op"
    assert reordered.after == first.after, (
        "the removable vector's order must not affect the bytes kept"
    )


@settings(max_examples=50, deadline=None)
@given(
    historical=st.lists(_EXTENSION, max_size=8),
    enrolled=st.lists(_EXTENSION, max_size=8),
    refused=st.lists(_EXTENSION, max_size=8),
)
def test_removable_extensions_property(
    historical: list[str], enrolled: list[str], refused: list[str]
) -> None:
    """The predicate is ordered, deduplicated and agrees with its definition."""
    enrolled_set = set(enrolled)
    refused_set = set(refused)
    expected: list[str] = []
    for extension in historical:
        if extension in expected:
            continue
        if extension not in enrolled_set or extension in refused_set:
            expected.append(extension)

    actual = weave_attributes.removable_extensions(historical, enrolled, refused)

    assert actual == tuple(expected), (
        f"unexpected removable set for historical={historical}, "
        f"enrolled={enrolled}, refused={refused}"
    )


def test_validate_historical_extensions_accepts_an_empty_vector() -> None:
    """An empty historical vector is a valid no-op input."""
    weave_attributes.validate_historical_extensions([])


def test_validate_historical_extensions_accepts_bare_ascii_entries() -> None:
    """Dots, plus signs, underscores and hyphens are legal extension characters."""
    weave_attributes.validate_historical_extensions(["d.ts", "c++", "x_y", "a-b", "7z"])


def test_cleanup_plan_is_immutable() -> None:
    """The plan is a value object so callers cannot mutate a computed result."""
    plan = weave_attributes.plan_cleanup(b"*.js merge=weave\n", ["js"])
    attribute = "after"

    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(plan, attribute, b"changed")


def test_no_change_plan_describes_an_unread_file() -> None:
    """A file that was not read must not be reported as empty content."""
    plan = weave_attributes.no_change_plan(["js", "md"])

    assert not plan.changed, "a no-change plan must not report a change"
    assert plan.removed_lines == (), "a no-change plan removes nothing"
    assert plan.removed_extensions == (), "no extension may be attributed"
    assert plan.removable_extensions == ("js", "md"), (
        "the computed removable set must still be reported"
    )
