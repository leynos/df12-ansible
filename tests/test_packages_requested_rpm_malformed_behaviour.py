"""Prove wrongly shaped package observations are diagnosed, not read as absence.

The packages verifier must never let a malformed ``package_facts`` result look
like an installed package or a missing one. This module drives the production
``requested_rpm_assertions.yml`` through real Ansible with observations that are
wrong at each level, and requires the stage responsible for that level to fail
with a diagnostic naming it.

The companion modules own the rest of the contract:
``test_packages_requested_rpm_verification_behaviour.py`` covers valid,
unavailable and cached observations, and
``test_packages_scenario_contract.py`` and
``test_packages_prepare_contract.py`` cover the structure of the plays.
"""

from __future__ import annotations

import dataclasses
import typing as typ

import pytest
from packages_verify_helpers import (
    TASK_MEMBERSHIP,
    TASK_RECORD_MAPPING,
    TASK_RECORD_SHAPE,
    package_record,
)

if typ.TYPE_CHECKING:
    from packages_verify_fixtures import PackagesVerificationCase

pytest_plugins = ("packages_verify_fixtures",)


@dataclasses.dataclass(frozen=True, slots=True)
class MalformedObservation:
    """One wrongly shaped observation, and the assertion that must catch it."""

    observation: dict[str, object]
    task: str
    expected: tuple[str, ...]


MALFORMED_OBSERVATIONS = [
    pytest.param(
        MalformedObservation(
            {"changed": False, "ansible_facts": "nope"},
            TASK_RECORD_MAPPING,
            ("packages was unreadable",),
        ),
        id="facts-not-a-mapping",
    ),
    pytest.param(
        MalformedObservation(
            {"changed": False, "ansible_facts": None},
            TASK_RECORD_MAPPING,
            ("NoneType", "packages was unreadable"),
        ),
        id="facts-are-null",
    ),
    pytest.param(
        MalformedObservation(
            {"changed": False, "ansible_facts": {"packages": ["ncdu"]}},
            TASK_RECORD_MAPPING,
            ("packages was list",),
        ),
        id="packages-not-a-mapping",
    ),
    pytest.param(
        MalformedObservation(
            {"changed": False, "ansible_facts": {"packages": None}},
            TASK_RECORD_MAPPING,
            ("packages was NoneType",),
        ),
        id="packages-are-null",
    ),
    pytest.param(
        MalformedObservation(
            {"changed": False, "ansible_facts": {"packages": "ncdu"}},
            TASK_RECORD_MAPPING,
            ("The RPM package observation is malformed", "packages was"),
        ),
        id="packages-are-a-string",
    ),
    pytest.param(
        MalformedObservation(
            {"changed": False, "ansible_facts": {"packages": {"ncdu": "1.0"}}},
            TASK_RECORD_SHAPE,
            ('"ncdu"', "non-empty list of version records"),
        ),
        id="record-is-a-string",
    ),
    pytest.param(
        MalformedObservation(
            {"changed": False, "ansible_facts": {"packages": {"ncdu": []}}},
            TASK_RECORD_SHAPE,
            ('"ncdu"',),
        ),
        id="record-is-empty",
    ),
    pytest.param(
        MalformedObservation(
            {"changed": False, "ansible_facts": {"packages": {"ncdu": None}}},
            TASK_RECORD_SHAPE,
            ('"ncdu"', "non-empty list of version records"),
        ),
        id="record-is-null",
    ),
    pytest.param(
        MalformedObservation(
            {"changed": False, "ansible_facts": {"packages": {"ncdu": ["1.0"]}}},
            TASK_RECORD_SHAPE,
            ('"ncdu"', "non-empty list of version records"),
        ),
        id="record-entries-are-strings",
    ),
    pytest.param(
        MalformedObservation(
            {
                "changed": False,
                "ansible_facts": {"packages": {"ncdu": [package_record("ncdu"), None]}},
            },
            TASK_RECORD_SHAPE,
            ('"ncdu"', "non-empty list of version records", "null"),
        ),
        id="record-entry-is-not-a-mapping",
    ),
    pytest.param(
        MalformedObservation(
            {"changed": False, "ansible_facts": {"packages": {"ncdu": {"a": 1}}}},
            TASK_RECORD_SHAPE,
            ('"ncdu"',),
        ),
        id="record-is-a-mapping",
    ),
]


@pytest.mark.parametrize("case", MALFORMED_OBSERVATIONS)
def test_malformed_observation_names_the_offending_level(
    packages_verification: PackagesVerificationCase,
    case: MalformedObservation,
) -> None:
    """A wrongly shaped result is diagnosed, never mistaken for absence."""
    result = packages_verification.run(case.observation)

    assert result.has_failures(), result
    diagnostic = packages_verification.message_for(case.task)
    missing = [fragment for fragment in case.expected if fragment not in diagnostic]
    assert not missing, f"the diagnostic is missing {missing}: {diagnostic!r}"
    assert not packages_verification.failures(TASK_MEMBERSHIP), (
        "a malformed observation must not be compared for membership"
    )
    assert not packages_verification.continued, (
        "a malformed observation must stop before the sentinel"
    )
