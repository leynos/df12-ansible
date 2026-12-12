"""Property tests for the system role's SSSD directory repair.

The tests parse the live Ansible role contract and model package-guarded
directory convergence across pre-states. Run them with
``pytest -q tests/test_system_role_properties.py``.
"""

from __future__ import annotations

import dataclasses
import itertools
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    load_yaml_tasks,
    task_module,
)

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
SYSTEM_TASKS: Path = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/system/tasks/main.yml"
)
METADATA_FIELDS: tuple[str, ...] = (
    "owner",
    "group",
    "mode",
    "seuser",
    "serole",
    "setype",
    "selevel",
)
INCORRECT_METADATA: dict[str, str] = {
    "owner": "root",
    "group": "root",
    "mode": "0755",
    "seuser": "system_u",
    "serole": "object_r",
    "setype": "var_log_t",
    "selevel": "s0",
}


@dataclasses.dataclass(frozen=True, slots=True)
class _DirectoryState:
    """Represent the observable state of the SSSD log directory."""

    exists: bool
    owner: str | None
    group: str | None
    mode: str | None
    seuser: str | None
    serole: str | None
    setype: str | None
    selevel: str | None


@dataclasses.dataclass(frozen=True, slots=True)
class _DirectoryContract:
    """Represent the directory contract parsed from the Ansible task."""

    path: str
    state: str
    owner: str
    group: str
    mode: str
    seuser: str
    serole: str
    setype: str
    selevel: str

    def target_state(self) -> _DirectoryState:
        """Return the directory state enforced by this contract."""
        return _DirectoryState(
            exists=True,
            owner=self.owner,
            group=self.group,
            mode=self.mode,
            seuser=self.seuser,
            serole=self.serole,
            setype=self.setype,
            selevel=self.selevel,
        )


@dataclasses.dataclass(frozen=True, slots=True)
class _RepairBinding:
    """Bind the transition model to the parsed role tasks."""

    guard: object
    contract: _DirectoryContract
    package_facts_index: int
    repair_index: int


@dataclasses.dataclass(frozen=True, slots=True)
class _ConvergeResult:
    """Represent the modelled state and change report after convergence."""

    state: _DirectoryState
    changed: bool


@dataclasses.dataclass(frozen=True, slots=True)
class _DirectoryPreState:
    """Describe whether a directory exists and which metadata is incorrect."""

    exists: bool
    incorrect_fields: frozenset[str]


def _require_string(arguments: dict[str, object], key: str) -> str:
    """Return a string task argument with a focused assertion failure."""
    value = arguments.get(key)
    assert isinstance(value, str), f"expected {key!r} to be a string, got {value!r}"
    return value


def _parse_repair_binding(tasks: list[YamlTask]) -> _RepairBinding:
    """Derive the transition model inputs from the parsed system role."""
    package_facts_task = find_yaml_task(
        tasks,
        "Gather installed package facts for system repairs",
    )
    repair_task = find_yaml_task(tasks, "Restore the SSSD log directory")
    arguments = task_module(repair_task, "ansible.builtin.file")
    contract = _DirectoryContract(
        path=_require_string(arguments, "path"),
        state=_require_string(arguments, "state"),
        owner=_require_string(arguments, "owner"),
        group=_require_string(arguments, "group"),
        mode=_require_string(arguments, "mode"),
        seuser=_require_string(arguments, "seuser"),
        serole=_require_string(arguments, "serole"),
        setype=_require_string(arguments, "setype"),
        selevel=_require_string(arguments, "selevel"),
    )
    return _RepairBinding(
        guard=repair_task.get("when"),
        contract=contract,
        package_facts_index=tasks.index(package_facts_task),
        repair_index=tasks.index(repair_task),
    )


@pytest.fixture(scope="module")
def repair_binding() -> _RepairBinding:
    """Return the SSSD repair contract parsed from the live role YAML."""
    tasks = load_yaml_tasks(SYSTEM_TASKS)
    package_facts_task = find_yaml_task(
        tasks,
        "Gather installed package facts for system repairs",
    )
    assert task_module(package_facts_task, "ansible.builtin.package_facts") == {
        "manager": "auto",
    }, "Package facts must use the auto manager"
    return _parse_repair_binding(tasks)


def _materialize_state(
    contract: _DirectoryContract,
    pre_state: _DirectoryPreState,
) -> _DirectoryState:
    """Build a concrete initial state relative to the parsed target contract."""
    if not pre_state.exists:
        return _DirectoryState(False, None, None, None, None, None, None, None)

    def metadata(field: str) -> str:
        """Return either parsed target metadata or its bounded alternative."""
        if field in pre_state.incorrect_fields:
            return INCORRECT_METADATA[field]
        value = getattr(contract, field)
        assert isinstance(value, str), (
            f"Contract field {field!r} must be a string, got {value!r}"
        )
        return value

    return _DirectoryState(
        exists=True,
        owner=metadata("owner"),
        group=metadata("group"),
        mode=metadata("mode"),
        seuser=metadata("seuser"),
        serole=metadata("serole"),
        setype=metadata("setype"),
        selevel=metadata("selevel"),
    )


def _converge(
    package_installed: bool,
    initial_state: _DirectoryState,
    contract: _DirectoryContract,
) -> _ConvergeResult:
    """Apply one modelled system-role converge to a directory state."""
    if not package_installed:
        return _ConvergeResult(state=initial_state, changed=False)

    target_state = contract.target_state()
    return _ConvergeResult(
        state=target_state,
        changed=initial_state != target_state,
    )


DIRECTORY_PRE_STATES: tuple[_DirectoryPreState, ...] = (
    _DirectoryPreState(exists=False, incorrect_fields=frozenset()),
    _DirectoryPreState(exists=True, incorrect_fields=frozenset()),
    *(
        _DirectoryPreState(exists=True, incorrect_fields=frozenset({field}))
        for field in METADATA_FIELDS
    ),
    _DirectoryPreState(
        exists=True,
        incorrect_fields=frozenset({"owner", "mode", "setype"}),
    ),
    _DirectoryPreState(
        exists=True,
        incorrect_fields=frozenset(METADATA_FIELDS),
    ),
)
REPAIR_CASES: tuple[tuple[bool, _DirectoryPreState], ...] = tuple(
    itertools.product((False, True), DIRECTORY_PRE_STATES)
)


def test_sssd_repair_model_is_bound_to_role_yaml(
    repair_binding: _RepairBinding,
) -> None:
    """Ensure the property model consumes the role's exact live contract."""
    assert repair_binding.guard == "'sssd-common' in ansible_facts.packages", (
        "SSSD repair must be guarded by installed package facts"
    )
    assert repair_binding.contract == _DirectoryContract(
        path="/var/log/sssd",
        state="directory",
        owner="sssd",
        group="sssd",
        mode="0770",
        seuser="_default",
        serole="_default",
        setype="_default",
        selevel="_default",
    ), "SSSD repair must enforce the RPM-owned directory contract"
    assert repair_binding.package_facts_index < repair_binding.repair_index, (
        "Package facts must precede the SSSD log directory repair"
    )


@given(case=st.sampled_from(REPAIR_CASES))
@settings(max_examples=len(REPAIR_CASES), derandomize=True)
def test_sssd_repair_transition_invariants(
    case: tuple[bool, _DirectoryPreState],
    repair_binding: _RepairBinding,
) -> None:
    """Exercise package guards, metadata repair, and repeated convergence."""
    package_installed, pre_state = case
    assert repair_binding.package_facts_index < repair_binding.repair_index, (
        "Package facts must precede the SSSD log directory repair"
    )
    initial_state = _materialize_state(repair_binding.contract, pre_state)
    first_converge = _converge(
        package_installed,
        initial_state,
        repair_binding.contract,
    )
    second_converge = _converge(
        package_installed,
        first_converge.state,
        repair_binding.contract,
    )

    if package_installed:
        target_state = repair_binding.contract.target_state()
        assert first_converge.state == target_state, (
            "Installed SSSD must converge to the directory contract"
        )
        assert first_converge.changed is (initial_state != target_state), (
            "Initial convergence must report whether it repairs the directory"
        )
        assert second_converge.state == target_state, (
            "Second installed-SSSD converge must preserve the directory contract"
        )
    else:
        assert first_converge.state == initial_state, (
            "Absent SSSD must preserve the complete directory state"
        )
        assert not first_converge.changed, (
            "Absent SSSD must not report a directory repair"
        )
        assert second_converge.state == initial_state, (
            "Second absent-SSSD converge must preserve the directory state"
        )

    assert not second_converge.changed, "Second converge must be idempotent"
