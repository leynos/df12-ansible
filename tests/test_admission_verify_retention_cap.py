"""Pin the admission retention assertion's effective record cap.

The package reports the cap it applies, not the configured zero: a segmented
store with no explicit cap reports ``none``, while the legacy in-place store
reports its historical 10,000-row bound.
"""

from __future__ import annotations

import json
import typing as typ

import pytest

if typ.TYPE_CHECKING:
    from admission_verify_role_fixtures import VerificationCase as _VerificationCase

pytest_plugins = ("admission_verify_role_fixtures",)


class _CapCase(typ.NamedTuple):
    """One configured policy and the report it must accept or reject."""

    max_bytes: int
    max_records: int
    reported: object
    succeeds: bool


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _CapCase(15_000_000_000, 0, None, True),
            id="segmented-none-is-no-cap",
        ),
        pytest.param(
            _CapCase(0, 0, None, True),
            id="unlimited-segmented-none",
        ),
        pytest.param(
            _CapCase(0, 4321, 4321, True),
            id="unlimited-explicit-cap",
        ),
        pytest.param(
            _CapCase(15_000_000_000, 0, 0, False),
            id="segmented-zero-is-not-none",
        ),
        pytest.param(
            _CapCase(12_582_912, 0, 10_000, True),
            id="legacy-defaults-to-10000",
        ),
        pytest.param(
            _CapCase(12_582_912, 0, None, False),
            id="legacy-none-is-wrong",
        ),
        pytest.param(
            _CapCase(15_000_000_000, 4321, 4321, True),
            id="explicit-cap-matches",
        ),
        pytest.param(
            _CapCase(15_000_000_000, 4321, 10_000, False),
            id="explicit-cap-ignores-legacy",
        ),
    ],
)
def test_the_record_cap_assertion_matches_the_reported_mode(
    verification_case: _VerificationCase, case: _CapCase
) -> None:
    """The effective cap depends on the reported mode and the explicit cap."""
    segmented = case.max_bytes == 0 or case.max_bytes > 12582912
    verification_case.role_variables.update({
        "admission_cache_outcomes": "record",
        "admission_cache_outcomes_max_age_days": 30,
        "admission_cache_outcomes_max_bytes": case.max_bytes,
        "admission_cache_outcomes_max_records": case.max_records,
        "admission_cache_outcomes_archive_headroom_bytes": 25165824,
    })
    status = {
        "healthy": True,
        "cache_mode": "sccache",
        "retention": {
            "limits": {
                "max_age_days": 30,
                "max_bytes": case.max_bytes,
                "max_records": case.reported,
                "headroom_bytes": 25165824,
                "segmented": segmented,
            }
        },
    }
    result = verification_case.run([
        {"rc": 0, "stdout": json.dumps(status), "stderr": ""}
    ])

    assert result.is_successful() == case.succeeds, (
        "the assertion must follow the effective cap the package reports"
    )
