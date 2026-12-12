"""Property tests for goose configuration helper invariants.

These Hypothesis tests exercise the pure rendering helpers in the goose
modules without running Ansible. Module wiring and idempotence against the
filesystem remain covered by the example-based unit tests.
"""

from ansible_collections.df12.agent_configs.plugins.modules import (
    goose_hints,
    goose_plugin,
)
from hypothesis import given
from hypothesis import strategies as st

MARKERS = st.from_regex(r"[a-z][a-z0-9-]{0,15}", fullmatch=True)
# Operator content must not contain managed-block markers so the round-trip
# invariants exercise genuinely external text. Reject the bare sentinel as well
# as the angle-bracket markers so generated examples never collide with a
# managed block.
OPERATOR_TEXT = st.text(
    alphabet=st.characters(
        blacklist_categories=("Cs", "Cc"),
        blacklist_characters="<",
    ),
    max_size=80,
).filter(lambda text: "ANSIBLE MANAGED BLOCK" not in text)
BODY_TEXT = st.text(
    alphabet=st.characters(blacklist_categories=("Cs", "Cc")),
    max_size=80,
)
EVENT_NAMES = st.sampled_from([
    "SessionEnd",
    "Stop",
    "PreToolUse",
    "PostToolUse",
    "UserPromptSubmit",
])
COMMAND_NAMES = st.from_regex(r"[a-z][a-z0-9-]{0,12}", fullmatch=True)
MATCHERS = st.one_of(st.none(), st.from_regex(r"[a-z]{1,8}", fullmatch=True))


@given(marker=MARKERS, content=BODY_TEXT)
def test_hints_upsert_is_idempotent(marker: str, content: str) -> None:
    """Upserting twice yields the same document as upserting once."""
    once = goose_hints.upsert_managed_block("", marker, content)
    twice = goose_hints.upsert_managed_block(once, marker, content)
    assert once == twice, "Assertion condition failed"


@given(marker=MARKERS, content=BODY_TEXT)
def test_hints_upsert_writes_exactly_one_block(marker: str, content: str) -> None:
    """An upserted document contains exactly one managed block."""
    document = goose_hints.upsert_managed_block("", marker, content)
    begin = f"<!-- BEGIN ANSIBLE MANAGED BLOCK: {marker} -->"
    end = f"<!-- END ANSIBLE MANAGED BLOCK: {marker} -->"
    assert document.count(begin) == 1, "Assertion condition failed"
    assert document.count(end) == 1, "Assertion condition failed"


@given(marker=MARKERS, operator=OPERATOR_TEXT, content=BODY_TEXT)
def test_hints_remove_restores_operator_content(
    marker: str, operator: str, content: str
) -> None:
    """Removing the managed block leaves the operator content intact."""
    upserted = goose_hints.upsert_managed_block(operator, marker, content)
    removed = goose_hints.remove_managed_block(upserted, marker)
    assert operator.strip() == removed.strip(), "Assertion condition failed"
    assert "ANSIBLE MANAGED BLOCK" not in removed, "Assertion condition failed"


@given(
    hooks=st.lists(
        st.fixed_dictionaries({
            "event": EVENT_NAMES,
            "command": COMMAND_NAMES,
            "matcher": MATCHERS,
        }),
        min_size=1,
        max_size=6,
    )
)
def test_plugin_hooks_document_preserves_every_command(
    hooks: list[dict[str, object]],
) -> None:
    """Every input hook command appears under its event in the document."""
    document = goose_plugin.build_hooks_document(hooks)
    events = document["hooks"]
    for hook in hooks:
        groups = events[hook["event"]]
        commands = [action["command"] for group in groups for action in group["hooks"]]
        assert hook["command"] in commands, "Assertion condition failed"


@given(
    hooks=st.lists(
        st.fixed_dictionaries({
            "event": EVENT_NAMES,
            "command": COMMAND_NAMES,
            "matcher": MATCHERS,
        }),
        min_size=1,
        max_size=6,
    )
)
def test_plugin_hooks_document_groups_by_matcher(
    hooks: list[dict[str, object]],
) -> None:
    """Within an event, each matcher value maps to exactly one group."""
    document = goose_plugin.build_hooks_document(hooks)
    for groups in document["hooks"].values():
        matchers = [group.get("matcher") for group in groups]
        assert len(matchers) == len(set(matchers)), "Assertion condition failed"
