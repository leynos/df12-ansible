"""Exercise the admission role's production outcome validation task.

Run the parsed task in an isolated role and inspect its Ansible result events.
"""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

import pytest
import yaml
from admission_package_install import ADMISSION_ROLE, role_defaults, task_named
from role_harness import RoleHarness, RoleHarnessConfig
from role_harness.runner_models import FailedRoleResult
from test_admission_install_check_mode import _event_files

VALIDATION_TASK = "Require a supported outcome recorder configuration"
RETENTION_TASK = "Require a supported cache-outcome retention policy"
ARCHIVE_TASK = "Require a supported archive timer configuration"
DESCRIPTOR_TASK = "Validate supervisor descriptor headroom"


def _task_event(
    tmp_path: Path, task_name: str, prior_events: set[Path]
) -> tuple[str, dict[str, object]]:
    """Read one named task's result from the new role-harness events."""
    matches = [
        event
        for path in _event_files(tmp_path / "runner") - prior_events
        if (event := json.loads(path.read_text(encoding="utf-8"))).get("event")
        in {"runner_on_ok", "runner_on_skipped", "runner_on_failed"}
        and event.get("event_data", {}).get("task") == task_name
    ]
    assert len(matches) == 1, f"expected one {task_name} result: {matches!r}"
    event = matches[0]
    data = typ.cast("dict[str, object]", event["event_data"])
    return typ.cast("str", event["event"]), typ.cast(
        "dict[str, object]", data.get("res", {})
    )


def _guard_harness(
    tmp_path: Path, role_name: str, task_names: tuple[str, ...]
) -> RoleHarness:
    """Run the named production guards in one disposable collection role."""
    collections = tmp_path / "ansible_collections"
    tasks = collections / f"validation_tests/contracts/roles/{role_name}/tasks"
    tasks.mkdir(parents=True)
    guards = [
        task_named(ADMISSION_ROLE / "tasks/main.yml", name) for name in task_names
    ]
    (tasks / "main.yml").write_text(yaml.safe_dump(guards), encoding="utf-8")
    return RoleHarness(
        tmp_path / "runner",
        f"validation_tests.contracts.{role_name}",
        config=RoleHarnessConfig(repo_root=tmp_path, collections_path=collections),
    )


@pytest.fixture
def validation_harness(tmp_path: Path) -> RoleHarness:
    """Run the current production validation task in a disposable role.

    Returns
    -------
    RoleHarness
        An isolated runner for the parsed admission validation task.
    """
    return _guard_harness(tmp_path, "outcome_guard", (VALIDATION_TASK,))


@pytest.mark.parametrize(
    ("cache_mode", "outcomes"),
    [
        ("sccache", "observe"),
        ("direct", "record"),
    ],
    ids=("unsupported-outcome", "record-requires-sccache"),
)
def test_outcome_validation_rejects_invalid_configuration(
    tmp_path: Path, validation_harness: RoleHarness, cache_mode: str, outcomes: str
) -> None:
    """Reject an unknown recorder value or recording without sccache."""
    result = validation_harness.converge({
        "admission_cache_mode": cache_mode,
        "admission_cache_outcomes": outcomes,
    })

    assert isinstance(result, FailedRoleResult), result
    event, task_result = _task_event(tmp_path, VALIDATION_TASK, set())
    assert event == "runner_on_failed", "the production guard must reject the input"
    assert "Recording cache outcomes requires cache_mode sccache." in str(
        task_result.get("msg", "")
    ), "the named validation task must explain the refusal"


@pytest.mark.parametrize(
    ("cache_mode", "outcomes"),
    [
        ("sccache", ""),
        ("sccache", "off"),
        ("sccache", "record"),
        ("direct", ""),
        ("direct", "off"),
    ],
    ids=(
        "sccache-omitted",
        "sccache-off",
        "sccache-record",
        "direct-omitted",
        "direct-off",
    ),
)
def test_outcome_validation_accepts_supported_configuration(
    tmp_path: Path, validation_harness: RoleHarness, cache_mode: str, outcomes: str
) -> None:
    """Let the supported recorder and cache-mode pairs reach role completion."""
    result = validation_harness.converge({
        "admission_cache_mode": cache_mode,
        "admission_cache_outcomes": outcomes,
    })

    assert result.is_successful(), result
    event, task_result = _task_event(tmp_path, VALIDATION_TASK, set())
    assert event == "runner_on_ok", "the production guard must run"
    assert task_result.get("changed") is False, "validation must not change state"


@pytest.fixture
def retention_harness(tmp_path: Path) -> RoleHarness:
    """Run the production retention and archive-timer guards in a disposable role.

    Returns
    -------
    RoleHarness
        An isolated runner for the two parsed policy tasks.
    """
    return _guard_harness(tmp_path, "retention_guard", (RETENTION_TASK, ARCHIVE_TASK))


class _PolicyCase(typ.NamedTuple):
    """One retention policy and the guard that must reject it."""

    overrides: dict[str, object]
    task: str
    message: str


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _PolicyCase(
                {"admission_cache_outcomes_max_age_days": -1},
                RETENTION_TASK,
                "max age days 0..365000",
            ),
            id="negative-age",
        ),
        pytest.param(
            _PolicyCase(
                {"admission_cache_outcomes_max_age_days": True},
                RETENTION_TASK,
                "integer values",
            ),
            id="boolean-as-age",
        ),
        pytest.param(
            _PolicyCase(
                {"admission_cache_outcomes_max_bytes": "15000000000.5"},
                RETENTION_TASK,
                "integer values",
            ),
            id="float-string-as-bytes",
        ),
        pytest.param(
            _PolicyCase(
                {"admission_cache_outcomes_max_records": "banana"},
                RETENTION_TASK,
                "integer values",
            ),
            id="text-as-records",
        ),
        pytest.param(
            _PolicyCase(
                {"admission_cache_outcomes_max_records": -1},
                RETENTION_TASK,
                "integer values",
            ),
            id="negative-records",
        ),
        # Jinja's int filter returns 0 for a string over 4300 digits, so an
        # overlong budget would otherwise pass as unlimited. The digit cap
        # must refuse it before the range checks ever see the zero.
        pytest.param(
            _PolicyCase(
                {"admission_cache_outcomes_max_bytes": "9" * 5000},
                RETENTION_TASK,
                "at most 19 digits",
            ),
            id="overlong-bytes",
        ),
        pytest.param(
            _PolicyCase(
                {"admission_cache_outcomes_max_age_days": "9" * 4300},
                RETENTION_TASK,
                "at most 19 digits",
            ),
            id="overlong-age",
        ),
        pytest.param(
            _PolicyCase(
                {"admission_cache_outcomes_max_records": "9" * 20},
                RETENTION_TASK,
                "at most 19 digits",
            ),
            id="twenty-digit-records",
        ),
        # The preset's range starts at zero, so an overlong value collapsing
        # to zero would otherwise be accepted as preset 0.
        pytest.param(
            _PolicyCase(
                {"admission_cache_outcomes_archive_preset": "9" * 5000},
                RETENTION_TASK,
                "at most 19 digits",
            ),
            id="overlong-preset",
        ),
        pytest.param(
            _PolicyCase(
                {"admission_cache_outcomes_archive_headroom_bytes": 12582911},
                RETENTION_TASK,
                "headroom at least 12582912",
            ),
            id="short-headroom",
        ),
        pytest.param(
            _PolicyCase(
                {"admission_cache_outcomes_archive_preset": 10},
                RETENTION_TASK,
                "preset 0..8",
            ),
            id="preset-out-of-range",
        ),
        pytest.param(
            _PolicyCase(
                {"admission_cache_outcomes_archive_preset": 9},
                RETENTION_TASK,
                "preset 0..8",
            ),
            id="preset-exceeds-memory-bound",
        ),
        pytest.param(
            _PolicyCase(
                {"admission_cache_outcomes_archive_io_weight": 0},
                RETENTION_TASK,
                "IOWeight 1..10000",
            ),
            id="io-weight-out-of-range",
        ),
        pytest.param(
            _PolicyCase(
                {"admission_cache_outcomes_archive_enabled": True},
                ARCHIVE_TASK,
                "requires cache_outcomes=record",
            ),
            id="archive-while-recording-off",
        ),
        pytest.param(
            _PolicyCase(
                {
                    "admission_cache_outcomes": "record",
                    "admission_cache_outcomes_archive_enabled": True,
                },
                ARCHIVE_TASK,
                "segmented byte budget",
            ),
            id="archive-under-legacy-budget",
        ),
    ],
)
def test_retention_validation_rejects_an_unsupported_policy(
    tmp_path: Path, retention_harness: RoleHarness, case: _PolicyCase
) -> None:
    """Reject invalid types, ranges and an archive timer under the legacy bound."""
    result = retention_harness.converge({**role_defaults(), **case.overrides})

    assert isinstance(result, FailedRoleResult), result
    event, task_result = _task_event(tmp_path, case.task, set())
    assert event == "runner_on_failed", "the production guard must reject the input"
    assert case.message in str(task_result.get("msg", "")), (
        f"{case.task} must name the rejected contract"
    )


RECORDING_POLICY = {
    "admission_cache_outcomes": "record",
    "admission_cache_outcomes_max_age_days": 30,
    "admission_cache_outcomes_max_bytes": 15_000_000_000,
    "admission_cache_outcomes_max_records": 0,
    "admission_cache_outcomes_archive_enabled": True,
}
# The site role renders these integers to decimal text; the guards must accept
# both representations.
STRING_POLICY = {
    **RECORDING_POLICY,
    "admission_cache_outcomes_max_age_days": "30",
    "admission_cache_outcomes_max_bytes": "15000000000",
    "admission_cache_outcomes_max_records": "0",
    "admission_cache_outcomes_archive_headroom_bytes": "25165824",
    "admission_cache_outcomes_archive_preset": "6",
    "admission_cache_outcomes_archive_io_weight": "10",
    "admission_cache_outcomes_archive_enabled": "True",
}


@pytest.mark.parametrize(
    "policy",
    [
        pytest.param(RECORDING_POLICY, id="recording-int"),
        pytest.param(STRING_POLICY, id="site-chain-strings"),
    ],
)
def test_retention_validation_accepts_supported_policies(
    tmp_path: Path, retention_harness: RoleHarness, policy: dict[str, object]
) -> None:
    """The 30-day / 15 GB policy reaches role completion as ints or text."""
    result = retention_harness.converge({**role_defaults(), **policy})

    assert result.is_successful(), result
    for name in (RETENTION_TASK, ARCHIVE_TASK):
        event, task_result = _task_event(tmp_path, name, set())
        assert event == "runner_on_ok", f"{name} must accept the policy"
        assert task_result.get("changed") is False, "validation must not change state"


@pytest.fixture
def descriptor_harness(tmp_path: Path) -> RoleHarness:
    """Run the production descriptor-limit guard in a disposable role.

    Returns
    -------
    RoleHarness
        An isolated runner for the parsed descriptor task.
    """
    return _guard_harness(tmp_path, "descriptor_guard", (DESCRIPTOR_TASK,))


class _DescriptorCase(typ.NamedTuple):
    """One descriptor value and the guard's expected verdict."""

    value: object
    is_accepted: bool
    message: str


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(_DescriptorCase(524288, True, ""), id="int"),
        pytest.param(_DescriptorCase("524288", True, ""), id="decimal-string"),
        pytest.param(_DescriptorCase("4096", True, ""), id="minimum-string"),
        pytest.param(_DescriptorCase(4095, False, "at least 4096"), id="below-minimum"),
        pytest.param(_DescriptorCase(True, False, "must be an integer"), id="boolean"),
        pytest.param(_DescriptorCase("banana", False, "must be an integer"), id="text"),
        pytest.param(_DescriptorCase(1.5, False, "must be an integer"), id="float"),
    ],
)
def test_descriptor_validation_accepts_numbers_and_decimal_strings(
    tmp_path: Path, descriptor_harness: RoleHarness, case: _DescriptorCase
) -> None:
    """The descriptor setting survives the site chain's string rendering."""
    result = descriptor_harness.converge({
        **role_defaults(),
        "admission_nofile_limit": case.value,
    })

    event, task_result = _task_event(tmp_path, DESCRIPTOR_TASK, set())
    if case.is_accepted:
        assert result.is_successful(), result
        assert event == "runner_on_ok", "a supported limit must pass"
    else:
        assert isinstance(result, FailedRoleResult), result
        assert event == "runner_on_failed", "the guard must reject the value"
        assert case.message in str(task_result.get("msg", "")), (
            "the refusal must name the problem"
        )
