"""Tests for the compiler_wrappers handover planning."""

from __future__ import annotations

from pathlib import Path

import pytest
from ansible_collections.df12.buildlimits.plugins.module_utils.codex_env import (
    ignored_addresses,
    refuse_ignored,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_files import (
    read_value,
    split_key,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_handover import (
    Change,
    Entry,
    HandoverError,
    Setting,
    plan_restore,
    plan_takeover,
)
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.compiler_wrappers_fixtures import (
    ADAPTER,
    NOTDEADYET,
    RUSTDOC,
)
from hypothesis import given
from hypothesis import strategies as st


def _apply(store: dict[tuple[str, str], str | None], changes: list[Change]) -> None:
    """Apply planned changes to an in-memory settings store."""
    for change in changes:
        store[change.path, change.key] = (
            change.value if change.state == "present" else None
        )


_prior = st.one_of(st.none(), st.sampled_from([NOTDEADYET, "sccache"]))


@given(priors=st.lists(_prior, min_size=1, max_size=4))
def test_a_takeover_and_restore_round_trip(priors: list[str | None]) -> None:
    """Restoring after a takeover puts every setting back as it was."""
    settings = [
        Setting(
            f"/c{index}.toml",
            "toml",
            "build.rustc-wrapper",
            ADAPTER,
            replaceable=(NOTDEADYET, "sccache"),
        )
        for index in range(len(priors))
    ]
    original = {s.address: prior for s, prior in zip(settings, priors, strict=True)}
    store = dict(original)
    record, changes, warnings, complete = plan_takeover(settings, store, [])
    assert warnings == [], warnings
    assert complete is True, "a first takeover has no retirements"
    _apply(store, changes)
    assert all(value == ADAPTER for value in store.values()), store
    again_record, again, warnings, complete = plan_takeover(settings, store, record)
    assert again == [], "a second takeover changes nothing"
    assert again_record == record, "a second takeover keeps the first record"
    assert warnings == [], warnings
    assert complete is True, "reapplying managed settings has no retirements"
    restore, warnings = plan_restore(record, store)
    _apply(store, restore)
    assert store == original, "every setting is back to its prior value"
    assert warnings == [], warnings
    assert plan_restore(record, store)[0] == [], "nothing remains to restore"


@given(
    priors=st.lists(_prior, min_size=1, max_size=4),
    retired=st.lists(st.booleans(), min_size=4, max_size=4),
)
def test_retiring_settings_restores_only_the_dropped_ones(
    priors: list[str | None], retired: list[bool]
) -> None:
    """Dropping settings while enabled puts back exactly those settings."""
    settings = [
        Setting(
            f"/c{index}.toml",
            "toml",
            "env.MOLD_JOBS",
            "1",
            replaceable=(NOTDEADYET, "sccache"),
        )
        for index in range(len(priors))
    ]
    original = {s.address: prior for s, prior in zip(settings, priors, strict=True)}
    store = dict(original)
    record, changes, _, _ = plan_takeover(settings, store, [])
    _apply(store, changes)
    kept_settings = [
        setting
        for setting, is_retired in zip(settings, retired, strict=False)
        if not is_retired
    ]
    pending, restores, warnings, complete = plan_takeover(kept_settings, store, record)
    _apply(store, restores)
    assert warnings == [], warnings
    for setting in settings:
        expected = "1" if setting in kept_settings else original[setting.address]
        assert store[setting.address] == expected, setting
    assert complete is (not restores), (
        "a pending restore leaves the takeover unfinished"
    )
    settled, again, _, done = plan_takeover(kept_settings, store, pending)
    assert again == [], "a restored setting needs no second restore"
    assert done is True, "the finishing pass completes the retirement"
    assert {entry.address for entry in settled} == {
        setting.address for setting in kept_settings
    }, "only managed settings stay recorded once the restores are applied"


def test_an_unknown_wrapper_is_refused_before_anything_changes() -> None:
    """A wrapper the handover does not know would be silently dropped."""
    known = Setting(
        "/a.toml", "toml", "build.rustc-wrapper", ADAPTER, replaceable=(NOTDEADYET,)
    )
    custom = Setting("/b.toml", "toml", "build.rustdoc", RUSTDOC)
    current = {known.address: NOTDEADYET, custom.address: "/opt/my-rustdoc"}
    with pytest.raises(HandoverError, match="/opt/my-rustdoc"):
        plan_takeover([known, custom], current, [])


def test_a_setting_changed_after_the_takeover_is_left_alone() -> None:
    """Restoring never overwrites a value someone else set since."""
    entry = Entry("/a.toml", "toml", "build.rustc-wrapper", NOTDEADYET, ADAPTER)
    changes, warnings = plan_restore([entry], {entry.address: "/opt/other"})
    assert changes == [], changes
    assert "/opt/other" in warnings[0], warnings


def test_a_moved_adapter_keeps_the_original_prior_value() -> None:
    """Changing the managed value never overwrites the recorded prior value."""
    old = Entry("/a.toml", "toml", "build.rustc-wrapper", NOTDEADYET, "/old/adapter")
    moved = Setting("/a.toml", "toml", "build.rustc-wrapper", ADAPTER)
    record, changes, warnings, complete = plan_takeover(
        [moved], {moved.address: "/old/adapter"}, [old]
    )
    assert record[0].prior == NOTDEADYET, record
    assert record[0].managed == ADAPTER, record
    assert changes[0].value == ADAPTER, changes
    assert warnings == [], warnings
    assert complete is True, "changing the managed value needs no retirement"


def test_omitted_setting_with_present_prior_is_restored_before_retirement() -> None:
    """A pending restore keeps its prior recoverable until the next pass."""
    entry = Entry("/a.toml", "toml", "env.RUSTC_WRAPPER", NOTDEADYET, ADAPTER)
    current: dict[tuple[str, str], str | None] = {entry.address: ADAPTER}

    pending, changes, warnings, complete = plan_takeover([], current, [entry])

    assert pending == [entry], pending
    assert changes == [
        Change(entry.path, entry.format, entry.key, "present", NOTDEADYET)
    ], "the prior string is restored before its record is removed"
    assert warnings == [], warnings
    assert complete is False, "the restore edit is still pending"

    _apply(current, changes)
    finished, changes, warnings, complete = plan_takeover([], current, pending)
    assert finished == [], finished
    assert changes == [], changes
    assert warnings == [], warnings
    assert complete is True, "the finishing pass drops the restored entry"


def test_omitted_setting_with_absent_prior_is_removed_before_retirement() -> None:
    """An absent prior is restored with an absent edit before record removal."""
    entry = Entry("/a.toml", "toml", "env.RUSTC_WRAPPER", None, ADAPTER)
    current = {entry.address: ADAPTER}

    pending, changes, warnings, complete = plan_takeover([], current, [entry])

    assert pending == [entry], pending
    assert changes == [Change(entry.path, entry.format, entry.key, "absent")], (
        "an absent prior is restored by removing the key"
    )
    assert warnings == [], warnings
    assert complete is False, "the absent edit is still pending"


def test_omitted_setting_already_at_its_prior_is_dropped_without_an_edit() -> None:
    """A setting restored by another actor needs no further edit or ownership."""
    entry = Entry("/a.toml", "toml", "env.RUSTC_WRAPPER", NOTDEADYET, ADAPTER)

    entries, changes, warnings, complete = plan_takeover(
        [], {entry.address: NOTDEADYET}, [entry]
    )

    assert entries == [], entries
    assert changes == [], changes
    assert warnings == [], warnings
    assert complete is True, "a setting already at its prior needs no edit"


def test_omitted_setting_changed_by_operator_is_warned_and_dropped() -> None:
    """Retirement preserves an operator's later value and reports the change."""
    entry = Entry("/a.toml", "toml", "env.RUSTC_WRAPPER", None, ADAPTER)

    entries, changes, warnings, complete = plan_takeover(
        [], {entry.address: "/opt/operator-wrapper"}, [entry]
    )

    assert entries == [], entries
    assert changes == [], changes
    assert "/opt/operator-wrapper" in warnings[0], warnings
    assert complete is True, "an operator-changed setting needs no restore edit"


def test_empty_settings_list_retires_every_recorded_entry() -> None:
    """An empty managed list still restores pending values and drops settled ones."""
    pending = Entry("/a.toml", "toml", "env.RUSTC_WRAPPER", None, ADAPTER)
    settled = Entry("/b.toml", "toml", "env.RUSTDOC", RUSTDOC, ADAPTER)

    entries, changes, warnings, complete = plan_takeover(
        [], {pending.address: ADAPTER, settled.address: RUSTDOC}, [pending, settled]
    )

    assert entries == [pending], entries
    assert changes == [Change(pending.path, pending.format, pending.key, "absent")], (
        "the pending entry is the only one that needs an edit"
    )
    assert warnings == [], warnings
    assert complete is False, "one retirement edit is still pending"


@pytest.mark.parametrize(
    ("key", "parts"),
    [("env.RUSTC_WRAPPER", ["env", "RUSTC_WRAPPER"]), (r"a\.b.c", ["a.b", "c"])],
)
def test_keys_split_on_unescaped_dots(key: str, parts: list[str]) -> None:
    """A backslash keeps a dot inside one key component."""
    assert split_key(key) == parts, key


def test_an_empty_key_component_is_refused() -> None:
    """A key such as ``env..X`` names nothing."""
    with pytest.raises(HandoverError, match="empty component"):
        split_key("env..X")


def test_a_setting_and_its_record_address_the_same_place() -> None:
    """A setting's address must equal the record entry's for the same place.

    ``plan_takeover`` builds its record keyed by ``Entry.address`` and then
    looks that record up with ``Setting.address``. Both properties are written
    out on two different classes, so if either gained a component the other
    lacked -- a format, say, or a normalized path -- the lookup would silently
    miss and every takeover would re-record a prior value it should have kept.
    """
    setting = Setting("/c.toml", "toml", "build.rustc-wrapper", ADAPTER)
    entry = Entry("/c.toml", "toml", "build.rustc-wrapper", NOTDEADYET, ADAPTER)

    assert setting.address == entry.address, (
        "the takeover lookup would miss its own record"
    )
    assert setting.address == ("/c.toml", "build.rustc-wrapper"), (
        "the address is the file and key, and nothing else"
    )


def test_a_non_string_value_is_refused(tmp_path: Path) -> None:
    """A table where a wrapper path belongs is not a value to record."""
    config = tmp_path / "config.toml"
    config.write_text("[build.rustc-wrapper]\npath = 'x'\n", encoding="utf-8")
    with pytest.raises(HandoverError, match="not a string"):
        read_value(str(config), "toml", "build.rustc-wrapper")


@pytest.mark.parametrize(
    ("current", "planned", "warned"),
    [
        ("/adapter", ["absent"], 0),
        (None, [], 0),
        ("/previous", [], 0),
        ("/operator", [], 1),
    ],
    ids=("managed", "removed", "prior", "changed-by-operator"),
)
def test_no_value_is_given_back_to_the_table_codex_ignores(
    current: str | None, planned: list[str], warned: int
) -> None:
    """A Codex ``env`` entry is only ever removed, then forgotten."""
    entry = Entry(
        "/h/.codex/config.toml", "toml", "env.RUSTC_WRAPPER", "/previous", "/adapter"
    )

    changes, warnings = plan_restore(
        [entry], {entry.address: current}, ignored=ignored_addresses([entry])
    )

    assert [change.state for change in changes] == planned, changes
    assert len(warnings) == warned, warnings


@pytest.mark.parametrize(
    ("path", "key"),
    [
        ("/h/.codex/config.toml", "mcp_servers.a.env.TOKEN"),
        ("/h/.claude/settings.json", "env.RUSTC_WRAPPER"),
    ],
    ids=("mcp-server-env", "claude-env"),
)
def test_other_env_tables_get_their_earlier_value_back(path: str, key: str) -> None:
    """Only the top-level Codex table is treated as ignored."""
    entry = Entry(path, "toml", key, "/previous", "/adapter")

    changes, _warnings = plan_restore(
        [entry], {entry.address: "/adapter"}, ignored=ignored_addresses([entry])
    )

    assert [change.value for change in changes] == ["/previous"], changes


@pytest.mark.parametrize("path", ["/h/.codex/config.toml", ".codex/config.toml"])
def test_a_takeover_of_the_ignored_table_is_refused_by_name(path: str) -> None:
    """The refusal names the key and where to put it instead."""
    setting = Setting(path, "toml", "env.RUSTC_WRAPPER", "/adapter")

    with pytest.raises(HandoverError, match=r"shell_environment_policy\.set") as raised:
        refuse_ignored([setting])

    assert f"env.RUSTC_WRAPPER in {path}" in str(raised.value), raised.value


_CODEX: str = "/h/.codex/config.toml"
# The writer reads a backslash before a character as that character.
_ESCAPED: str = r"e\nv.RUSTC_WRAPPER"


def test_an_escaped_spelling_of_the_ignored_table_is_refused() -> None:
    """The refusal splits a key as the writer does."""
    assert split_key(_ESCAPED)[0] == "env", "the writer lands in the env table"

    with pytest.raises(HandoverError, match=r"shell_environment_policy\.set"):
        refuse_ignored([Setting(_CODEX, "toml", _ESCAPED, "/adapter")])


def test_an_escaped_recorded_key_is_removed_not_restored() -> None:
    """Retirement judges a recorded key the same way."""
    entry = Entry(_CODEX, "toml", _ESCAPED, "/previous", "/adapter")

    changes, _warnings = plan_restore(
        [entry], {entry.address: "/adapter"}, ignored=ignored_addresses([entry])
    )

    assert [change.state for change in changes] == ["absent"], changes


@pytest.mark.parametrize(
    "path", ["/h/.codex/side/../config.toml", "/h/.codex//./config.toml"]
)
def test_another_spelling_of_the_path_is_the_same_file(path: str) -> None:
    """The path is classified in its normal form."""
    with pytest.raises(HandoverError, match=r"shell_environment_policy\.set"):
        refuse_ignored([Setting(path, "toml", "env.A", "/adapter")])


def test_an_ignored_entry_whose_prior_is_the_managed_value_is_removed() -> None:
    """Nothing reads the table, so an equal earlier value does not keep it."""
    entry = Entry(_CODEX, "toml", "env.A", "/adapter", "/adapter")

    changes, _warnings = plan_restore(
        [entry], {entry.address: "/adapter"}, ignored=ignored_addresses([entry])
    )

    assert [change.state for change in changes] == ["absent"], changes


def test_an_escaped_dot_does_not_name_the_ignored_table() -> None:
    r"""``env\\.x`` is one key named ``env.x``, outside the table."""
    refuse_ignored([Setting(_CODEX, "toml", r"env\.x", "/adapter")])


def test_a_malformed_key_in_a_setting_is_refused() -> None:
    """It cannot be told where such a key would be written."""
    with pytest.raises(HandoverError, match="empty component"):
        refuse_ignored([Setting(_CODEX, "toml", "env..X", "/adapter")])


def test_a_malformed_recorded_key_is_not_judged() -> None:
    """A bad record of an absent file must not stop the run."""
    entry = Entry(_CODEX, "toml", "env..X", None, "/adapter")

    assert ignored_addresses([entry]) == frozenset(), "left to the reader"


@pytest.mark.parametrize("path", [_CODEX, "/h/.claude/settings.json"])
def test_a_json_key_is_not_split_as_a_toml_key(path: str) -> None:
    """The TOML rules apply to TOML items only."""
    refuse_ignored([Setting(path, "json", "env..X", "/adapter")])
