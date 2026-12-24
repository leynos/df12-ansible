"""What the role records when it displaces plugins, and what rollback restores.

Each test renders the production expression against chosen plugin entries. The
cases are the contract; the properties in
``test_rust_glancer_displacement_properties.py`` check the same rules over
generated entries.
"""

from __future__ import annotations

import typing as typ

import pytest
from rust_glancer_expression_support import (
    ANALYZER_PLUGINS,
    GLANCER,
    displacement_record,
    plugin_states,
    render_fact,
    rollback_plan,
    slurped,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

OFFICIAL, DIRECTORY = ANALYZER_PLUGINS
CONSTRAINT = [">=1.0.0"]


def test_states_name_what_each_entry_is() -> None:
    """False is disabled, null is absent, and any other value is enabled."""
    values = {"a@m": True, "b@m": False, "c@m": None, "d@m": CONSTRAINT}

    states = plugin_states(values)

    assert [states[key] for key in values] == [
        "enabled",
        "disabled",
        "absent",
        "enabled",
    ], "a plugin's state must follow its value"


def test_the_record_keeps_what_the_user_wrote() -> None:
    """A plain true is recorded as enabled, and anything else as itself."""
    record = displacement_record(
        {OFFICIAL: True, "tools@m": CONSTRAINT, DIRECTORY: False}, None
    )

    assert record == {
        OFFICIAL: "enabled",
        "tools@m": {"value": CONSTRAINT},
        DIRECTORY: "disabled",
    }, "an array of constraints must be recorded as written, not as enabled"


def test_the_configured_identifiers_are_recorded_even_when_absent() -> None:
    """A rust-analyzer identifier the user never had is recorded as absent."""
    assert displacement_record({}, None) == {OFFICIAL: "absent", DIRECTORY: "absent"}, (
        "an explicit false is written for them, so rollback must remove it"
    )


def test_a_recorded_state_is_never_overwritten() -> None:
    """After the first run the entry reads disabled, which the user never chose."""
    first = displacement_record({OFFICIAL: CONSTRAINT}, None)
    second = displacement_record({OFFICIAL: False}, first)

    assert second[OFFICIAL] == {"value": CONSTRAINT}, "the recorded value must be kept"


@pytest.mark.parametrize(
    ("before", "value"),
    [("enabled", True), ({"value": CONSTRAINT}, CONSTRAINT)],
    ids=["plain-true", "constraints"],
)
def test_rollback_restores_the_value_the_user_wrote(
    before: object, value: object
) -> None:
    """An enabled entry comes back as written, not as a bare true.

    Parameters
    ----------
    before : object
        What the record holds for the entry.
    value : object
        What the settings entry held.
    """
    plan = rollback_plan({OFFICIAL: False}, {OFFICIAL: before})

    assert plan == [{"id": OFFICIAL, "before": "enabled", "value": value}], (
        "the restored value must be the recorded one"
    )


def test_rollback_removes_what_the_user_never_had() -> None:
    """An absent entry is removed again, not enabled."""
    plan = rollback_plan({OFFICIAL: False}, {OFFICIAL: "absent"})

    assert plan == [{"id": OFFICIAL, "before": "absent", "value": None}], (
        "an entry the user never had must be removed"
    )


def test_rollback_leaves_disabled_and_changed_entries_alone() -> None:
    """The user's own disable stays, and an entry they re-enabled is kept."""
    plan = rollback_plan(
        {OFFICIAL: False, DIRECTORY: True},
        {OFFICIAL: "disabled", DIRECTORY: "enabled"},
    )

    assert plan == [], "only recorded entries that still read false are restored"


def test_the_glancer_entry_is_never_displaced() -> None:
    """The plugin the role enables is not in its own record."""
    record = displacement_record({GLANCER: True, OFFICIAL: True}, None)

    assert GLANCER not in record, "the role must not record the plugin it enables"


def _enabled_after(
    values: cabc.Mapping[str, object], record: cabc.Mapping[str, object]
) -> list[str]:
    """Work out which Rust plugins are enabled once rollback has run."""
    return render_fact(
        "rollback.yml",
        "Work out which Rust plugins stay enabled",
        "rust_glancer_rust_enabled_after",
        {
            "rust_glancer_rust_analyzer_plugins": ANALYZER_PLUGINS,
            "rust_glancer_plugin_id": GLANCER,
            "rust_glancer_plugin_states": plugin_states(values),
            "rust_glancer_record_stat": {"stat": {"exists": True}},
            "rust_glancer_record_slurp": slurped(record),
            "rust_glancer_restore": rollback_plan(values, record),
        },
    )


def test_a_plugin_the_owner_re_enabled_counts_as_a_rust_server_after_rollback() -> None:
    """The warning that no server is enabled must not fire for it."""
    record = {OFFICIAL: "enabled", DIRECTORY: "absent"}

    assert _enabled_after({OFFICIAL: True, DIRECTORY: False}, record) == [OFFICIAL], (
        "an entry the owner re-enabled is still a Rust server"
    )


def test_a_restored_plugin_counts_as_a_rust_server_after_rollback() -> None:
    """An entry the rollback enables again counts too."""
    record = {OFFICIAL: {"value": CONSTRAINT}}

    assert _enabled_after({OFFICIAL: False}, record) == [OFFICIAL], (
        "a restored entry is a Rust server"
    )


def test_no_rust_server_is_enabled_when_nothing_is_restored_or_re_enabled() -> None:
    """The genuine absent-entry case keeps its warning."""
    record = {OFFICIAL: "absent", DIRECTORY: "disabled"}

    assert _enabled_after({OFFICIAL: False, DIRECTORY: False}, record) == [], (
        "rollback leaves no Rust server, which the warning must say"
    )
