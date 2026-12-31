"""Prove every CodeGraph daemon fixture module reaches its default gates.

The daemon scenario under ``ansible/ansible_collections/df12/workstation/roles/
agent_tools/molecule/rocky10-codegraph-daemon`` is formatted, linted and
typechecked only because ``CODEGRAPH_DAEMON_FIXTURES_PY`` names each module in
the Makefile. A module added to that tree but omitted from the list is invisible
to both Ruff passes, both Pylint tiers and the collection typecheck, while the
existing routing contracts still pass because they compare the Makefile with its
own literals.

This contract discovers the tree on disk instead. It compares that inventory
with the subjects each real recipe receives, and it proves the behaviour in
disposable copies of the Makefile and scenario so the checkout is never
modified. The explicit Makefile list and the independent typecheck literal
remain authoritative; an exception is allowed only through the reviewed
``INTENTIONAL_EXCLUSIONS`` register.
"""

from __future__ import annotations

import shutil
import typing as typ
from pathlib import Path

import pytest
from codegraph_fixture_disposable_tree import (
    OMISSION_CASES,
    OmissionCase,
    assert_baseline_passes,
    build_disposable_tree,
    enrol_fixture,
    omit_from_one_gate,
    record_targets,
)
from codegraph_fixture_gate_contract import (
    GATE_NAMES,
    SCENARIO,
    SCENARIO_PREFIX,
    VERIFY_SEQUENCE,
    discover_fixture_modules,
    discover_symlinked_directories,
    path_is_covered,
    subjects_by_gate,
)
from codegraph_fixture_gate_exclusions import (
    INTENTIONAL_EXCLUSIONS,
    Exclusion,
    ExclusionError,
    evaluate_gates,
    gated_inventory,
    literal_oracle_gaps,
    render_reports,
    validate_exclusions,
)
from coderabbit_cli_test_utils import MAKEFILE, REPO_ROOT
from test_makefile_typecheck import CODEGRAPH_DAEMON_FIXTURE_PATHS

LIBRARY_FIXTURE: typ.Final = f"{SCENARIO_PREFIX}library/codegraph_quota_parser_info.py"
TYPECHECK_GATE: typ.Final = "typecheck-collection"


def test_discovery_finds_the_current_fixture_inventory() -> None:
    """Discovery finds every fixture module the literal oracles currently name."""
    inventory = discover_fixture_modules(REPO_ROOT)
    expected = (*CODEGRAPH_DAEMON_FIXTURE_PATHS, LIBRARY_FIXTURE)
    missing = tuple(sorted(set(expected) - set(inventory)))
    assert not missing, (
        "discovery must find every fixture module the literal oracles name; "
        f"missing={missing!r}, discovered={inventory!r}"
    )


def test_scenario_has_no_symlinked_directories() -> None:
    """A symlinked directory could hide modules from the inventory."""
    symlinked = discover_symlinked_directories(REPO_ROOT)
    assert not symlinked, (
        "the scenario must not hide fixture modules behind symlinked "
        f"directories: {symlinked!r}"
    )


def test_fixture_inventory_reaches_every_default_gate(tmp_path: Path) -> None:
    """Every daemon fixture reaches all eight default gates in the checkout."""
    inventory = discover_fixture_modules(REPO_ROOT)
    validate_exclusions(inventory, INTENTIONAL_EXCLUSIONS)
    reports = evaluate_gates(
        inventory, record_targets(tmp_path, REPO_ROOT), INTENTIONAL_EXCLUSIONS
    )
    assert not any(report.missing for report in reports), render_reports(reports)


def test_typecheck_literal_covers_the_fixture_inventory() -> None:
    """The independent typecheck literal names every non-excluded fixture."""
    discovered = discover_fixture_modules(REPO_ROOT)
    inventory = gated_inventory(discovered, INTENTIONAL_EXCLUSIONS)
    missing_typecheck, stale = literal_oracle_gaps(
        discovered,
        inventory,
        frozenset(CODEGRAPH_DAEMON_FIXTURE_PATHS),
        INTENTIONAL_EXCLUSIONS,
    )
    assert not missing_typecheck, (
        "the literal typecheck suffix list must name every files/ fixture: "
        f"{missing_typecheck!r}"
    )
    assert not stale, (
        f"the typecheck suffix list names a path outside the inventory: {stale!r}"
    )


def test_typecheck_only_exclusion_clears_the_literal_requirement() -> None:
    """A typecheck-only exclusion needs no literal entry."""
    path = f"{SCENARIO_PREFIX}files/typecheck_excused.py"
    exclusions = {path: Exclusion((TYPECHECK_GATE,), "Excused from typing.")}
    missing, stale = literal_oracle_gaps((path,), (path,), frozenset(), exclusions)
    assert not missing, "the excluded path must not need a literal entry"
    assert not stale, "an absent literal entry is not stale"


def test_fully_excluded_enrolled_fixture_keeps_its_literal_valid() -> None:
    """A fully excluded fixture leaves the gated inventory but is not stale."""
    path = f"{SCENARIO_PREFIX}files/fully_excused.py"
    discovered = (path,)
    inventory = gated_inventory(
        discovered, {path: Exclusion(GATE_NAMES, "The file is not Python.")}
    )
    missing_typecheck, stale = literal_oracle_gaps(
        discovered,
        inventory,
        frozenset({path}),
        {path: Exclusion(GATE_NAMES, "The file is not Python.")},
    )
    assert not inventory, "the exclusion waives every gate"
    assert not missing_typecheck, "a fully excluded path must not need the ty oracle"
    assert not stale, "an existing literal remains valid while the file exists"


@pytest.mark.parametrize(
    ("path", "exclusion", "message"),
    [
        pytest.param(
            "",
            Exclusion(("ruff-lint",), "reason"),
            "outside the fixture inventory",
            id="stale-path",
        ),
        pytest.param(
            VERIFY_SEQUENCE,
            Exclusion(("ruff-lint",), "   "),
            "written reason",
            id="empty-reason",
        ),
        pytest.param(
            VERIFY_SEQUENCE,
            Exclusion(("not-a-gate",), "reason"),
            "unknown gates",
            id="unknown-gate",
        ),
        pytest.param(
            VERIFY_SEQUENCE,
            Exclusion((), "reason"),
            "at least one gate",
            id="no-gates",
        ),
    ],
)
def test_exclusion_register_rejects_unusable_entries(
    path: str, exclusion: Exclusion, message: str
) -> None:
    """An exclusion must name a live path, a known gate and a written reason."""
    with pytest.raises(ExclusionError, match=message):
        validate_exclusions((VERIFY_SEQUENCE,), {path: exclusion})


def test_fully_excluded_fixture_leaves_the_gated_inventory() -> None:
    """A path excused from every gate no longer needs a literal enrolment."""
    path = f"{SCENARIO_PREFIX}files/fully_excused.py"
    exclusions = {path: Exclusion(GATE_NAMES, "The file is not Python.")}
    inventory = (path, VERIFY_SEQUENCE)
    assert gated_inventory(inventory, exclusions) == (VERIFY_SEQUENCE,), (
        "an exclusion that names every gate must remove only its own path"
    )


@pytest.mark.parametrize(
    ("fixture", "subjects", "expected"),
    [
        pytest.param("files/x.py", ("files/x.py",), True, id="exact"),
        pytest.param("files/nested/x.py", ("files",), True, id="ancestor"),
        pytest.param("files/nested/x.py", ("files/",), True, id="trailing-separator"),
        pytest.param("files/x.py", ("files-old",), False, id="near-miss-ancestor"),
        pytest.param("files/x.py", ("files/sub",), False, id="unrelated-ancestor"),
        pytest.param("files/x.py", ("other",), False, id="absent"),
    ],
)
def test_path_coverage_is_exact_or_separator_bounded(
    fixture: str, subjects: tuple[str, ...], expected: bool
) -> None:
    """An ancestor covers a descendant only across a path separator."""
    assert path_is_covered(fixture, subjects) is expected, (
        f"{fixture!r} covered by {subjects!r} should be {expected}"
    )


def test_unlisted_fixture_fails_every_gate_then_clears_when_enrolled(
    tmp_path: Path,
) -> None:
    """A new unlisted module is reported everywhere and clears on enrolment."""
    tree = build_disposable_tree(tmp_path)
    assert_baseline_passes(tmp_path / "baseline", tree, INTENTIONAL_EXCLUSIONS)
    probe = tree.root / SCENARIO / "files" / "codegraph_fixture_unlisted_probe.py"
    probe.write_text('"""An unlisted fixture module."""\n', encoding="utf-8")
    inventory = discover_fixture_modules(tree.root)
    relative = probe.relative_to(tree.root).as_posix()
    reports = evaluate_gates(
        inventory,
        record_targets(tmp_path / "probe", tree.root),
        INTENTIONAL_EXCLUSIONS,
    )
    assert all(report.missing == (relative,) for report in reports), render_reports(
        reports
    )
    enrol_fixture(tree.root / "Makefile", relative)
    reports = evaluate_gates(
        inventory,
        record_targets(tmp_path / "enrolled", tree.root),
        INTENTIONAL_EXCLUSIONS,
    )
    assert not any(report.missing for report in reports), render_reports(reports)


def test_nested_and_shebang_fixtures_are_discovered_and_reported(
    tmp_path: Path,
) -> None:
    """Nested modules and extensionless Python shebang files join the check."""
    tree = build_disposable_tree(tmp_path)
    nested = tree.root / SCENARIO / "files" / "nested" / "codegraph_fixture_nested.py"
    nested.parent.mkdir()
    nested.write_text('"""A nested fixture module."""\n', encoding="utf-8")
    shebang = tree.root / SCENARIO / "files" / "codegraph_fixture_shebang"
    shebang.write_text(
        '#!/usr/bin/env python3\n"""A shebang fixture module."""\n',
        encoding="utf-8",
    )
    not_python = tree.root / SCENARIO / "files" / "codegraph_fixture_plain"
    not_python.write_text("not Python\n", encoding="utf-8")
    inventory = discover_fixture_modules(tree.root)
    expected = {
        nested.relative_to(tree.root).as_posix(),
        shebang.relative_to(tree.root).as_posix(),
    }
    assert expected <= set(inventory), (
        f"discovery must find nested and shebang fixtures; got {inventory!r}"
    )
    assert not_python.relative_to(tree.root).as_posix() not in inventory, (
        "an extensionless file without a Python shebang is not a fixture"
    )
    reports = evaluate_gates(
        inventory,
        record_targets(tmp_path / "probes", tree.root),
        INTENTIONAL_EXCLUSIONS,
    )
    for report in reports:
        assert set(report.missing) == expected, render_reports(reports)


def test_disposable_copy_preserves_and_reports_symlinked_fixtures(
    tmp_path: Path,
) -> None:
    """A symlinked fixture stays a symlink and must still reach every gate."""
    source = tmp_path / "source"
    files = source / SCENARIO / "files"
    files.mkdir(parents=True)
    shutil.copy2(MAKEFILE, source / "Makefile")
    target = files / "codegraph_fixture_target.py"
    target.write_text('"""A symlink target."""\n', encoding="utf-8")
    link = files / "codegraph_fixture_link.py"
    link.symlink_to(target.name)
    tree = build_disposable_tree(tmp_path / "copied", source_root=source)
    copied_link = tree.root / SCENARIO / "files" / link.name
    link_relative = link.relative_to(source).as_posix()
    assert copied_link.is_symlink(), "the copy must preserve a fixture symlink"
    assert target.relative_to(source).as_posix() in tree.inventory, (
        "the symlink target remains a discovered fixture"
    )
    assert link_relative in tree.inventory, "a symlinked fixture must be discovered"
    reports = evaluate_gates(
        tree.inventory, record_targets(tmp_path / "copied-runs", tree.root), {}
    )
    for report in reports:
        assert link_relative in report.missing, (
            f"the {report.name} gate must report the unlisted symlink"
        )


def test_symlinked_directory_is_reported(tmp_path: Path) -> None:
    """A symlinked directory is reported rather than silently followed."""
    files = tmp_path / "source" / SCENARIO / "files"
    files.mkdir(parents=True)
    real = files / "real"
    real.mkdir()
    link = files / "linked"
    link.symlink_to(real.name)
    found = discover_symlinked_directories(tmp_path / "source")
    assert found == (link.relative_to(tmp_path / "source").as_posix(),), (
        f"a symlinked directory must be reported: {found!r}"
    )


def _control_path(
    gate: str, inventory: tuple[str, ...], exclusions: dict[str, Exclusion]
) -> str:
    """Return a fixture path the gate still receives."""
    for path in (VERIFY_SEQUENCE, *inventory):
        exclusion = exclusions.get(path)
        if exclusion is None or gate not in exclusion.gates:
            return path
    message = f"no gated fixture path for the {gate} omission control"
    raise AssertionError(message)


def test_control_path_skips_a_registered_exclusion() -> None:
    """A registered gate exclusion leaves another control path available."""
    exclusions = {VERIFY_SEQUENCE: Exclusion(("ruff-lint",), "Excused.")}
    selected = _control_path("ruff-lint", (VERIFY_SEQUENCE, "other.py"), exclusions)
    assert selected == "other.py", (
        "the control must move to a path the gate still receives"
    )


@pytest.mark.parametrize("case", OMISSION_CASES, ids=lambda case: case.gate)
def test_single_gate_omission_is_detected_independently(
    tmp_path: Path, case: OmissionCase
) -> None:
    """Filtering one recipe line fails only that gate and keeps the others."""
    baseline = build_disposable_tree(tmp_path / "baseline")
    baseline_recordings = record_targets(tmp_path / "baseline-runs", baseline.root)
    baseline_reports = evaluate_gates(
        baseline.inventory, baseline_recordings, INTENTIONAL_EXCLUSIONS
    )
    assert not any(report.missing for report in baseline_reports), render_reports(
        baseline_reports
    )
    baseline_subjects = subjects_by_gate(baseline_recordings)
    mutated = build_disposable_tree(tmp_path / "mutated")
    control_path = _control_path(case.gate, mutated.inventory, INTENTIONAL_EXCLUSIONS)
    omit_from_one_gate(mutated.root / "Makefile", case, control_path)
    recordings = record_targets(tmp_path / "mutated-runs", mutated.root)
    reports = evaluate_gates(mutated.inventory, recordings, INTENTIONAL_EXCLUSIONS)
    subjects = subjects_by_gate(recordings)
    missing = {report.name: report.missing for report in reports if report.missing}
    assert missing == {case.gate: (control_path,)}, render_reports(reports)
    for name, gate_subjects in subjects.items():
        if name == case.gate:
            assert gate_subjects == tuple(
                subject
                for subject in baseline_subjects[name]
                if subject != control_path
            ), f"the {name} mutation must remove only the control path"
        else:
            assert gate_subjects == baseline_subjects[name], (
                f"the {name} subjects must not change when {case.gate} is mutated"
            )


def test_intentional_exclusion_suppresses_only_its_named_gates(
    tmp_path: Path,
) -> None:
    """A justified exclusion clears its gates while the others still report."""
    tree = build_disposable_tree(tmp_path)
    probe = tree.root / SCENARIO / "files" / "codegraph_fixture_unlisted_probe.py"
    probe.write_text('"""An excused fixture module."""\n', encoding="utf-8")
    inventory = discover_fixture_modules(tree.root)
    relative = probe.relative_to(tree.root).as_posix()
    excused = ("fmt-python-format", "ruff-lint")
    exclusions = {
        **INTENTIONAL_EXCLUSIONS,
        relative: Exclusion(excused, "The probe is a control fixture."),
    }
    validate_exclusions(inventory, exclusions)
    reports = evaluate_gates(
        inventory, record_targets(tmp_path / "runs", tree.root), exclusions
    )
    for report in reports:
        expected = () if report.name in excused else (relative,)
        assert report.missing == expected, render_reports(reports)
