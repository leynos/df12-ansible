"""Documentation contracts for the repository Ansible observability policy."""

import typing as typ

from documentation_projection import (
    missing_pattern_messages,
    section_pattern_checks,
)
from documentation_snapshots import DocumentationTexts

ANSIBLE_OBSERVABILITY_HEADING: typ.Final[str] = "Ansible Observability"

ANSIBLE_OBSERVABILITY_PATTERNS: typ.Final[tuple[tuple[str, str], ...]] = (
    (
        "native signals",
        r"descriptive task names.*`changed`.*`skipped`.*`ok`.*play recap",
    ),
    (
        "decision boundaries",
        r"decision boundar.*source selection.*skip.*install",
    ),
    (
        "failure boundaries",
        r"failure boundar.*native.*insufficient.*diagnos",
    ),
    (
        "verbosity-gated diagnostics",
        r"`ansible\.builtin\.debug`.*`verbosity:`",
    ),
    (
        "structured task results",
        r"`register`.*`failed_when`.*`changed_when`",
    ),
    (
        "assertion messages",
        r"`ansible\.builtin\.assert`.*`fail_msg`.*`success_msg`",
    ),
    (
        "secret protection",
        r"never log.*secret.*`no_log: true`",
    ),
    (
        "fixture boundary",
        r"CI fixture.*test-only.*production role",
    ),
    (
        "Weave judgement",
        r"Weave.*source-aware.*verbosity",
    ),
    (
        "Rocky bootstrap judgement",
        r"Rocky 10.*repo.*bootstrap.*no.*debug",
    ),
)


def test_developers_guide_documents_ansible_observability_policy(
    documentation_texts: DocumentationTexts,
) -> None:
    """Verify the guide distinguishes useful role signals from debug noise."""
    pattern_checks = section_pattern_checks(
        documentation_texts.developers_guide,
        ANSIBLE_OBSERVABILITY_HEADING,
        ANSIBLE_OBSERVABILITY_PATTERNS,
    )
    missing_patterns = missing_pattern_messages(pattern_checks)

    assert not missing_patterns, "\n".join(missing_patterns)
