"""Exercise the packages RPM verification through real Ansible execution.

The production scenario observes the installed RPMs with one
``ansible.builtin.package_facts`` call and then hands the registered result to
``requested_rpm_assertions.yml``. This module drives that shipped assertion file
with controlled observations, so the diagnostics reach the operator exactly as
the scenario would produce them.

The native module is not re-tested here: whether ``package_facts`` can import
the RPM binding on a Rocky 10 container is what the Molecule scenario proves.
What this module proves is everything downstream of the registration, including
that a genuinely skipped or failed query cannot be satisfied by a package fact
an earlier run left in the host's cache.

Wrongly shaped observations have their own module,
``test_packages_requested_rpm_malformed_behaviour.py``, because proving that
each malformed level is diagnosed rather than read as absence is a distinct
responsibility from the valid, unavailable and cached observations here.

Diagnostics are asserted by exact fragment rather than by snapshot. The
``type_debug`` names in the malformed-result messages differ between
ansible-core releases (``str`` against ``AnsibleUnicode``) without any change
in behaviour, so a snapshot would pin a portability artefact rather than a
contract.
"""

from __future__ import annotations

import dataclasses
import typing as typ

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from packages_verify_helpers import (
    ASSERTION_TASKS,
    OMIT,
    TASK_FRESH_OBSERVATION,
    TASK_MEMBERSHIP,
    TASK_RECORD_SHAPE,
    TOOLS,
    Observation,
    empty_cache_preamble,
    failed_query_preamble,
    installed,
    package_record,
    skipped_query_preamble,
)

if typ.TYPE_CHECKING:
    from packages_verify_fixtures import PackagesVerificationCase

pytest_plugins = ("packages_verify_fixtures",)

MISSING_PREFIX = "Missing requested DNF tools in Rocky 10:"


def test_all_requested_tools_present_verifies_read_only(
    packages_verification: PackagesVerificationCase,
) -> None:
    """A complete observation passes every assertion and changes nothing."""
    result = packages_verification.run(installed(*TOOLS))

    assert result.is_successful(), result
    assert result.changed_count == 0, "verification must remain read-only"
    assert packages_verification.started_tasks[: len(ASSERTION_TASKS)] == list(
        ASSERTION_TASKS
    ), "every staged assertion must run, in its declared order"
    assert packages_verification.continued, "verified tools must reach the sentinel"
    assert "All 3 requested DNF tools are installed" in packages_verification.messages(
        "runner_on_ok", TASK_MEMBERSHIP
    ), "the success message must report the complete vector"


def test_multiple_installed_records_still_count_as_present(
    packages_verification: PackagesVerificationCase,
) -> None:
    """Several versions or architectures of one package are one presence."""
    observation = installed(
        ("ncdu", "1.19", "x86_64"),
        ("ncdu", "1.18", "i686"),
        ("rpm-build", "4.19", "x86_64"),
        "tmt+provision-container",
    )

    result = packages_verification.run(observation)

    assert result.is_successful(), result
    assert packages_verification.continued, (
        "a package installed for more than one architecture must still pass"
    )


def test_unrequested_records_are_not_inspected(
    packages_verification: PackagesVerificationCase,
) -> None:
    """Only the requested names are inspected for record shape."""
    observation = installed(*TOOLS)
    facts = typ.cast("dict[str, object]", observation["ansible_facts"])
    packages = typ.cast("dict[str, object]", facts["packages"])
    packages["rpmbuild"] = "a binary, not a package, and not requested"

    result = packages_verification.run(observation)

    assert result.is_successful(), (
        "an unexpected record for an unrequested name must not fail the scenario"
    )


def test_one_missing_tool_is_named_exactly_as_requested(
    packages_verification: PackagesVerificationCase,
) -> None:
    """The negative control names the one absent tool, punctuation included."""
    result = packages_verification.run(installed("ncdu", "rpm-build"))

    assert result.has_failures(), result
    diagnostic = packages_verification.message_for(TASK_MEMBERSHIP)
    assert f"{MISSING_PREFIX} tmt+provision-container" in diagnostic, (
        f"the diagnostic must name the absent tool, got {diagnostic!r}"
    )
    assert "malformed" not in diagnostic, (
        "a valid observation of an absent package is not a malformed observation"
    )
    assert not packages_verification.continued, (
        "a missing tool must stop the scenario before the sentinel"
    )


def test_several_missing_tools_are_reported_in_vector_order(
    packages_verification: PackagesVerificationCase,
) -> None:
    """Every absent name is listed, in the order the vector declares them."""
    result = packages_verification.run(installed("ncdu", "rpmbuild"))

    assert result.has_failures(), result
    assert f"{MISSING_PREFIX} rpm-build, tmt+provision-container" in (
        packages_verification.message_for(TASK_MEMBERSHIP)
    ), "the diagnostic must list the absent names themselves, in vector order"


@given(installed_names=st.sets(st.sampled_from(TOOLS)))
# The harness is deliberately shared: each run rewrites the fixture role,
# clears its event log and removes the sentinel, so no observation survives
# into the next generated subset.
@settings(
    max_examples=8,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
def test_missing_names_are_the_complement_in_vector_order(
    packages_verification: PackagesVerificationCase,
    installed_names: set[str],
) -> None:
    """Any installed subset reports exactly the rest, in vector order.

    The requested vector has three names, so it has eight possible installed
    subsets, and Hypothesis generates examples from that space without
    promising every subset appears in one run. For an incomplete subset the
    membership diagnostic must be exactly the prefix followed by the missing
    names in vector order, which rules out both a missing name and a
    superfluous one. For a complete subset verification must succeed and
    continue.
    """
    result = packages_verification.run(installed(*sorted(installed_names)))
    missing = [name for name in TOOLS if name not in installed_names]

    if not missing:
        assert result.is_successful(), result
        assert packages_verification.continued, (
            "a complete subset must reach the sentinel"
        )
        return

    assert result.has_failures(), result
    diagnostic = packages_verification.message_for(TASK_MEMBERSHIP)
    expected = f"{MISSING_PREFIX} {', '.join(missing)}"
    assert diagnostic == expected, (
        f"the diagnostic must be exactly {expected!r}, got {diagnostic!r}"
    )
    assert not packages_verification.continued, (
        "an incomplete subset must stop before the sentinel"
    )


def test_fresh_observation_wins_over_an_empty_cached_fact(
    packages_verification: PackagesVerificationCase,
) -> None:
    """A complete fresh result passes even when an empty cache is present."""
    result = packages_verification.run(
        installed(*TOOLS), preamble=empty_cache_preamble()
    )

    assert result.is_successful(), result
    assert packages_verification.continued, (
        "a fresh complete observation must not be judged by a cached empty fact"
    )


def test_valid_empty_observation_reports_every_tool_as_missing(
    packages_verification: PackagesVerificationCase,
) -> None:
    """An empty, well-formed mapping is a successful observation of absence."""
    result = packages_verification.run(installed())

    assert result.has_failures(), result
    assert f"{MISSING_PREFIX} ncdu, rpm-build, tmt+provision-container" in (
        packages_verification.message_for(TASK_MEMBERSHIP)
    ), "an empty mapping must report the whole vector, not a malformed record"
    assert not packages_verification.failures(TASK_RECORD_SHAPE), (
        "an empty mapping has no malformed record to report"
    )


@dataclasses.dataclass(frozen=True, slots=True)
class UnavailableQuery:
    """One way a fresh observation can be missing, and its diagnosis."""

    observation: Observation
    outcome: str


UNAVAILABLE_QUERIES = [
    pytest.param(UnavailableQuery(OMIT, "undefined result"), id="undefined-result"),
    pytest.param(
        UnavailableQuery(
            {"changed": False, "skipped": True, "skip_reason": "False"},
            "skipped",
        ),
        id="skipped-result",
    ),
    pytest.param(
        UnavailableQuery(
            {
                "changed": False,
                "failed": True,
                "msg": "Unsupported package managers requested",
                "warnings": ["no usable backend"],
            },
            "failed",
        ),
        id="failed-result",
    ),
    pytest.param(
        UnavailableQuery(
            {
                "changed": False,
                "failed": True,
                "msg": "Could not detect a supported package manager",
                "ansible_facts": {
                    "packages": {name: [package_record(name)] for name in TOOLS}
                },
            },
            "failed",
        ),
        id="failed-result-with-package-facts",
    ),
    pytest.param(
        UnavailableQuery({"changed": False}, "result without package facts"),
        id="without-package-facts",
    ),
    pytest.param(
        UnavailableQuery("not a result", "not a mapping"),
        id="non-mapping-result",
    ),
]


@pytest.mark.parametrize("case", UNAVAILABLE_QUERIES)
def test_unavailable_observation_is_reported_before_any_comparison(
    packages_verification: PackagesVerificationCase,
    case: UnavailableQuery,
) -> None:
    """A query that observed nothing fails with its own outcome, not a count."""
    result = packages_verification.run(case.observation)

    assert result.has_failures(), result
    diagnostic = packages_verification.message_for(TASK_FRESH_OBSERVATION)
    assert f"query outcome: {case.outcome}" in diagnostic, (
        f"the diagnostic must report the {case.outcome!r} outcome, got {diagnostic!r}"
    )
    assert not packages_verification.failures(TASK_MEMBERSHIP), (
        "an unavailable observation must not be compared for membership"
    )
    assert not packages_verification.continued, (
        "an unavailable observation must stop before the sentinel"
    )


def test_failed_query_diagnostic_preserves_the_module_error(
    packages_verification: PackagesVerificationCase,
) -> None:
    """A failed query reports the module's own message and warnings."""
    result = packages_verification.run({
        "changed": False,
        "failed": True,
        "msg": "Could not detect a supported package manager",
        "warnings": ["Failed to import the required Python library (rpm)"],
    })

    assert result.has_failures(), result
    diagnostic = packages_verification.message_for(TASK_FRESH_OBSERVATION)
    assert "Could not detect a supported package manager" in diagnostic, (
        "the diagnostic must carry the module's failure message"
    )
    assert "Failed to import the required Python library (rpm)" in diagnostic, (
        "the diagnostic must carry the module's warnings"
    )


@dataclasses.dataclass(frozen=True, slots=True)
class BlockedQuery:
    """A genuine skip or failure staged behind a populated package fact cache."""

    preamble: str
    fragments: tuple[str, ...]


BLOCKED_QUERIES = [
    pytest.param(
        BlockedQuery(skipped_query_preamble(), ("query outcome: skipped",)),
        id="skipped",
    ),
    pytest.param(
        BlockedQuery(
            failed_query_preamble(),
            ("query outcome: failed", "Unsupported package managers requested"),
        ),
        id="failed",
    ),
]


@pytest.mark.parametrize("case", BLOCKED_QUERIES)
def test_cached_package_fact_cannot_satisfy_a_blocked_query(
    packages_verification: PackagesVerificationCase,
    case: BlockedQuery,
) -> None:
    """A skipped or failed registration cannot be satisfied by an earlier fact.

    The preamble seeds ``ansible_facts.packages`` with every requested name
    before the real module blocks, so a verifier that read the ambient fact
    instead of the registered result would pass here.
    """
    result = packages_verification.run(preamble=case.preamble)

    assert result.has_failures(), result
    diagnostic = packages_verification.message_for(TASK_FRESH_OBSERVATION)
    missing = [fragment for fragment in case.fragments if fragment not in diagnostic]
    assert not missing, f"the diagnostic is missing {missing}: {diagnostic!r}"
    assert not packages_verification.failures(TASK_MEMBERSHIP), (
        "a cached package fact must not let membership pass"
    )
    assert not packages_verification.continued, (
        "a blocked query must stop before the sentinel"
    )


@pytest.mark.parametrize(
    ("observation", "succeeds"),
    [
        (installed(*TOOLS), True),
        (installed("ncdu", "rpm-build"), False),
    ],
    ids=["all-present", "one-missing"],
)
def test_check_mode_still_evaluates_every_assertion(
    packages_verification: PackagesVerificationCase,
    observation: dict[str, object],
    succeeds: bool,
) -> None:
    """Check mode observes and asserts; it never skips the verification."""
    result = packages_verification.run(observation, check=True)

    assert packages_verification.started_tasks[: len(ASSERTION_TASKS)] == list(
        ASSERTION_TASKS
    ), "check mode must run every staged assertion"
    assert not [
        task
        for task in ASSERTION_TASKS
        if packages_verification.messages("runner_on_skipped", task)
    ], "check mode must not skip an assertion"
    assert result.changed_count == 0, "check mode must not report a change"
    assert result.is_successful() == succeeds, (
        "check mode must reach the same verdict as a normal run"
    )
    assert packages_verification.continued == succeeds, (
        "check mode must not continue past a failed membership assertion"
    )


def test_fixture_package_records_keep_the_backend_shape() -> None:
    """Guard the record shape the injected observations claim to reproduce."""
    record = package_record("ncdu")

    assert list(record) == ["name", "version", "release", "epoch", "arch", "source"], (
        "the injected records must keep the fields the RPM backend reports"
    )
