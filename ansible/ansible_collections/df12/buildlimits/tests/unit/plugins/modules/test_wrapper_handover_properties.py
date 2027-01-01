"""Property tests for compiler-wrapper handover planning."""

from __future__ import annotations

import dataclasses as dc

from ansible_collections.df12.buildlimits.plugins.module_utils.codex_env import (
    ignored_addresses,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_handover import (
    Change,
    Entry,
    Setting,
    plan_takeover,
)
from hypothesis import given
from hypothesis import strategies as st

type _Case = tuple[bool, bool, int, tuple[str, str]]


@dc.dataclass(slots=True)
class _RetirementScenario:
    """Generated planner inputs and their expected state transitions."""

    record: list[Entry] = dc.field(default_factory=list)
    settings: list[Setting] = dc.field(default_factory=list)
    current: dict[tuple[str, str], str | None] = dc.field(default_factory=dict)
    expected_record: dict[tuple[str, str], Entry] = dc.field(default_factory=dict)
    supplied_record: dict[tuple[str, str], Entry] = dc.field(default_factory=dict)
    expected_changes: dict[tuple[str, str], Change] = dc.field(default_factory=dict)
    expected_warnings: list[tuple[str, str]] = dc.field(default_factory=list)
    pending_count: int = 0

    def add(self, index: int, case: _Case) -> None:
        """Add one generated address and its chosen current value."""
        prior_is_absent, supplied, state, (path, table) = case
        # A takeover cannot name the ignored table, so only a record can.
        supplied = supplied and not (table == "env" and ".codex/" in path)
        key = f"{table}.KEY_{index}"
        prior = None if prior_is_absent else f"/prior/{index}"
        managed = f"/managed/{index}"
        entry = Entry(path, "toml", key, prior, managed)
        self.record.append(entry)
        if supplied:
            self._add_supplied(entry, index, state)
        else:
            self._add_omitted(entry, index, state)

    def _add_supplied(self, entry: Entry, index: int, raw_state: int) -> None:
        """Model an existing managed address that remains supplied."""
        current_state = raw_state % 2
        value = f"/next/{index}"
        setting = Setting(
            entry.path,
            entry.format,
            entry.key,
            value,
            replaceable=() if entry.prior is None else (entry.prior,),
        )
        self.settings.append(setting)
        self.current[entry.address] = (
            entry.prior if current_state == 0 else entry.managed
        )
        updated = Entry(entry.path, entry.format, entry.key, entry.prior, value)
        self.expected_record[entry.address] = updated
        self.supplied_record[entry.address] = updated
        self.expected_changes[entry.address] = Change(
            entry.path, entry.format, entry.key, "present", value
        )

    def _add_omitted(self, entry: Entry, index: int, state: int) -> None:
        """Model an omitted address at its prior, managed or operator value."""
        match state:
            case 0:
                self.current[entry.address] = entry.prior
            case 1:
                self.current[entry.address] = entry.managed
                self.expected_record[entry.address] = entry
                given_back = None if ignored_addresses([entry]) else entry.prior
                change_state = "absent" if given_back is None else "present"
                self.expected_changes[entry.address] = Change(
                    entry.path, entry.format, entry.key, change_state, given_back
                )
                self.pending_count += 1
            case _:
                operator_value = f"/operator/{index}"
                self.current[entry.address] = operator_value
                self.expected_warnings.append((entry.key, operator_value))


_PLACES = st.tuples(
    st.sampled_from([
        "/codex/config.toml",
        "/h/.codex/config.toml",
        ".codex/config.toml",
    ]),
    st.sampled_from(["env", "shell_environment_policy.set"]),
)


def _build_scenario(cases: list[_Case]) -> _RetirementScenario:
    """Build unique mixed records from generated state choices."""
    scenario = _RetirementScenario()
    for index, case in enumerate(cases):
        scenario.add(index, case)
    return scenario


def _apply_changes(
    current: dict[tuple[str, str], str | None], changes: list[Change]
) -> None:
    """Apply planner changes to the in-memory configuration."""
    for change in changes:
        current[change.path, change.key] = (
            change.value if change.state == "present" else None
        )


@given(
    cases=st.lists(
        st.tuples(
            st.booleans(),
            st.booleans(),
            st.integers(min_value=0, max_value=2),
            _PLACES,
        ),
        min_size=1,
        max_size=8,
    )
)
def test_retirement_preserves_mixed_record_state_transitions(
    cases: list[_Case],
) -> None:
    """Retirement restores managed values, warns on edits, and keeps pending priors."""
    scenario = _build_scenario(cases)
    ignored = ignored_addresses(scenario.record)
    record, changes, warnings, complete = plan_takeover(
        scenario.settings, scenario.current, scenario.record, ignored=ignored
    )
    assert not [c for c in changes if (c.path, c.key) in ignored and c.value], (
        "no earlier value is written to the ignored table"
    )

    assert {entry.address: entry for entry in record} == scenario.expected_record, (
        "retained records match pending restores"
    )
    assert {(change.path, change.key): change for change in changes} == (
        scenario.expected_changes
    ), "planned edits match the generated prior and managed states"
    assert len(changes) == len(scenario.expected_changes), (
        "each planned address is unique"
    )
    assert len(warnings) == len(scenario.expected_warnings), warnings
    for key, operator_value in scenario.expected_warnings:
        assert any(
            key in warning and operator_value in warning for warning in warnings
        ), f"operator value for {key} should produce a warning"
    assert complete is (scenario.pending_count == 0), (
        "only pending restores delay completion"
    )

    _apply_changes(scenario.current, changes)
    finished, remaining_changes, remaining_warnings, finished_complete = plan_takeover(
        scenario.settings, scenario.current, record, ignored=ignored
    )

    assert {entry.address: entry for entry in finished} == scenario.supplied_record, (
        "the finishing pass retires restored omitted entries"
    )
    assert remaining_changes == [], remaining_changes
    assert remaining_warnings == [], remaining_warnings
    assert finished_complete is True, "the finishing pass retires restored entries"
