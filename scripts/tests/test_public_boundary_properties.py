"""Property tests for ``INV-GUARD-SOUND`` and ``INV-GUARD-SCOPE``.

``INV-GUARD-SOUND``: every deny-list match in a public-bound file is reported
unless an allowlist entry names that path and class. ``INV-GUARD-SCOPE``: no
file outside the manifest is scanned or reported.

Both are checked against ``expected_findings``, an oracle that reads the
generated placement and shares no code with the scanner. A property test that
a broken scanner also passes proves nothing, so this module also runs three
seeded faults through the same check and requires each to be rejected, and
counts the kinds of file the generator produced so the properties cannot pass
over a strategy that never plants anything.
"""

from __future__ import annotations

import collections
import dataclasses as dc
import typing as typ

import pytest
from hypothesis import HealthCheck, given, settings
from public_boundary import ScanResult, parse_lists, scan
from public_boundary_fixtures import DENYLIST, MANIFEST, PRIVATE_PATHS, SPLIT_PENDING
from public_boundary_rules import find_violations, parse_allowlist, parse_denylist
from public_boundary_trees import LABELS, Tree, expected_findings, trees

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    type Scanner = cabc.Callable[[Tree], ScanResult]

BOUNDED: typ.Final = settings(
    max_examples=60,
    deadline=None,
    derandomize=True,
    suppress_health_check=[HealthCheck.too_slow],
)
# A seeded fault only shows on trees that exercise it (an exemption beside a
# planted line of the other class, say), which is roughly one tree in ten, so
# the fault hunt draws more trees than the properties do. It is derandomized,
# so a pass here is repeatable rather than lucky.
FAULT_HUNT: typ.Final = settings(BOUNDED, max_examples=400)
LISTS: typ.Final = parse_lists(
    MANIFEST.replace("root-public.txt\n", ""), PRIVATE_PATHS, SPLIT_PENDING
)
PATTERNS: typ.Final = parse_denylist(DENYLIST)


def _real_scan(tree: Tree) -> ScanResult:
    """Scan *tree* with the guard under test."""
    return scan(tree.as_files(), LISTS, PATTERNS, parse_allowlist(tree.allowlist_toml))


def _first_line_only(tree: Tree) -> ScanResult:
    """Seeded fault: a scanner that reads only the first line of each file."""
    clipped = {
        path: None if text is None else text.split("\n", maxsplit=1)[0] + "\n"
        for path, text in tree.as_files().items()
    }
    return scan(clipped, LISTS, PATTERNS, parse_allowlist(tree.allowlist_toml))


def _ignores_scope(tree: Tree) -> ScanResult:
    """Seeded fault: a scanner that reports files whatever list they are in."""
    real = _real_scan(tree)
    everything = find_violations(
        tree.as_files(), PATTERNS, parse_allowlist(tree.allowlist_toml)
    )
    return ScanResult(everything, real.unclassified, real.ambiguous)


def _ignores_class(tree: Tree) -> ScanResult:
    """Seeded fault: every allowlist entry excuses both classes on its paths."""
    widened = "".join(
        dc.replace(exemption, label=label).toml
        for exemption in tree.exemptions
        for label in LABELS
    )
    return scan(tree.as_files(), LISTS, PATTERNS, parse_allowlist(widened))


def _reported(result: ScanResult) -> set[tuple[str, int, str]]:
    """Return a scan's findings as comparable triples."""
    return {(item.path, item.line, item.label) for item in result.violations}


def _agrees_with_oracle(scanner: Scanner, tree: Tree) -> None:
    """Fail unless *scanner* reports exactly what the oracle expects of *tree*."""
    result = scanner(tree)
    expected = expected_findings(tree)
    assert result.unclassified == [], "generated paths are all listed"
    assert result.ambiguous == [], "generated paths each match one list"
    assert _reported(result) == expected, (
        f"missing {sorted(expected - _reported(result))}, "
        f"spurious {sorted(_reported(result) - expected)}"
    )


@BOUNDED
@given(trees())
def test_guard_reports_exactly_the_public_findings(tree: Tree) -> None:
    """INV-GUARD-SOUND and INV-GUARD-SCOPE: the report equals the oracle's."""
    _agrees_with_oracle(_real_scan, tree)


@BOUNDED
@given(trees())
def test_guard_never_reports_a_file_outside_the_manifest(tree: Tree) -> None:
    """INV-GUARD-SCOPE: private and pending files cannot fail the gate."""
    reported_paths = {item.path for item in _real_scan(tree).violations}

    assert all(path.startswith("pub/") for path in reported_paths), (
        f"out-of-scope paths reported: {sorted(reported_paths)}"
    )


@pytest.mark.parametrize(
    "fault",
    [_first_line_only, _ignores_scope, _ignores_class],
    ids=lambda f: f.__name__,
)
def test_the_property_rejects_each_seeded_fault(fault: Scanner) -> None:
    """Non-vacuity: the oracle comparison fails for a deliberately broken guard."""

    @FAULT_HUNT
    @given(trees())
    def check(tree: Tree) -> None:
        """Run the oracle comparison against the faulty scanner."""
        _agrees_with_oracle(fault, tree)

    with pytest.raises(AssertionError):
        check()


def test_the_strategy_covers_every_case_the_properties_depend_on() -> None:
    """Non-vacuity: planted and clean files occur in and out of scope."""
    seen: collections.Counter[str] = collections.Counter()

    @BOUNDED
    @given(trees())
    def survey(tree: Tree) -> None:
        """Classify each generated file by scope and content."""
        for planted in tree.files:
            if planted.is_binary:
                seen["binary"] += 1
                continue
            is_planted = any(planted.lines)
            seen[f"{planted.scope}-{'planted' if is_planted else 'clean'}"] += 1
        seen["exempted-finding"] += len({
            (planted.path, number, label)
            for planted in tree.files
            if planted.scope == "pub" and not planted.is_binary
            for number, labels in enumerate(planted.lines, start=1)
            for label in labels
            if any(item.covers(planted.path, label) for item in tree.exemptions)
        })
        seen["reported-finding"] += len(expected_findings(tree))

    survey()

    required = [
        "pub-planted",
        "pub-clean",
        "priv-planted",
        "pend-planted",
        "binary",
        "exempted-finding",
        "reported-finding",
    ]
    assert all(seen[name] > 0 for name in required), (
        f"the generator never produced some required case: {dict(seen)}"
    )
