"""Tests for reading a toolchain project and judging its lock.

The failures worth testing here are the quiet ones: a lock that has silently
stopped describing its manifest, and a requirement that vanished from the
manifest while the lock kept pinning it. Both are exercised offline against
temporary project trees, so the suite needs neither a network nor a resolved
environment — which is the point, because the gate runs the same judgement
before uv is allowed to resolve anything.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from molecule_toolchain_fixtures import RequirementSets, write_project
from molecule_toolchain_project import (
    ToolchainReportError,
    file_digest,
    load_project,
    lock_check,
)

# The two requirements the drift tests edit independently. Spelling them once
# keeps each test's intent to the single direction it asserts.
LOCKED_CORE = '    { name = "ansible-core", specifier = "==2.20.5" },\n'
EXTRA_IN_MANIFEST = '    "ansible-core[podman]==2.20.5",\n'


def test_agreeing_manifest_and_lock_pass(tmp_path: Path) -> None:
    """A lock that carries exactly the declared requirements is accepted."""
    check = lock_check(load_project(write_project(tmp_path / "agreeing")))

    assert check.ok, (
        f"an agreeing project must pass; missing={check.missing} extra={check.extra}"
    )
    assert check.missing == (), "an agreeing lock must name nothing as missing"
    assert check.extra == (), "an agreeing lock must carry nothing extra"


def test_requirement_added_to_manifest_is_reported_missing(tmp_path: Path) -> None:
    """A requirement the manifest declares but the lock lacks is named."""
    project = write_project(
        tmp_path / "missing",
        requirements=RequirementSets(
            dependencies='    "ansible-core==2.20.5",\n    "pytest",\n',
        ),
    )

    check = lock_check(load_project(project))

    assert not check.ok, "a manifest that outruns its lock must not pass"
    assert check.missing == ("pytest",), (
        f"the added requirement must be named; got {check.missing}"
    )


def test_requirement_removed_from_manifest_is_reported_extra(tmp_path: Path) -> None:
    """A requirement the lock still carries after removal is named.

    This is the quieter drift: ``uv lock`` would drop it, so a lock that keeps
    it no longer describes the declared intent while still resolving.
    """
    project = write_project(
        tmp_path / "extra",
        requirements=RequirementSets(
            requires_dist=LOCKED_CORE + '    { name = "pytest" },\n',
        ),
    )

    check = lock_check(load_project(project))

    assert not check.ok, "a lock that outruns its manifest must not pass"
    assert check.extra == ("pytest",), (
        f"the removed requirement must be named; got {check.extra}"
    )


def test_dropped_driver_extra_is_reported(tmp_path: Path) -> None:
    """Dropping an extra from a requirement is drift, not a cosmetic edit.

    The extra is what selects the OCI driver plugin, so losing it from the
    declared requirement while the lock still carries the bare form means the
    two no longer describe the same environment.
    """
    project = write_project(
        tmp_path / "extra-loss",
        requirements=RequirementSets(
            dependencies=EXTRA_IN_MANIFEST,
            requires_dist=LOCKED_CORE,
        ),
        optional="[project.optional-dependencies]\npodman = [\n]\n",
    )

    check = lock_check(load_project(project))

    assert not check.ok, "a driver extra present only in the manifest is drift"
    assert check.missing == ("ansible-core[podman]==2.20.5",), (
        f"the manifest's extra-bearing requirement must be named; got {check.missing}"
    )
    assert check.extra == ("ansible-core==2.20.5",), (
        f"the lock's bare requirement must be named; got {check.extra}"
    )


def test_requirement_order_and_spacing_do_not_fail_the_check(tmp_path: Path) -> None:
    """Extras and specifiers are compared canonically, not textually.

    A regenerated lock may spell the same requirement with different spacing or
    extra ordering. Failing on that would make the check noise rather than a
    signal, so the comparison normalizes both sides.
    """
    project = write_project(
        tmp_path / "canonical",
        requirements=RequirementSets(
            dependencies='    "ansible-core[extra-b,extra-a] >= 2.20, < 2.21",\n',
            requires_dist=(
                '    { name = "ansible-core", extras = ["extra-a", "extra-b"], '
                'specifier = ">=2.20,<2.21" },\n'
            ),
        ),
    )

    check = lock_check(load_project(project))

    assert check.ok, (
        f"equivalent spellings must agree; missing={check.missing} extra={check.extra}"
    )


def test_dotted_and_underscored_spellings_are_the_same_requirement(
    tmp_path: Path,
) -> None:
    """PEP 503 makes ``zope.interface`` and ``zope-interface`` one project.

    A manifest and a lock are written by different tools — one by hand, one by
    ``uv lock`` — and they do not have to pick the same separator. Folding
    case and underscores but not dots would report a faithfully locked
    requirement as both missing from the lock and extra in it, which reads as
    drift where the two files agree.
    """
    project = write_project(
        tmp_path / "dotted",
        requirements=RequirementSets(
            dependencies='    "zope.interface>=5",\n',
            requires_dist='    { name = "zope-interface", specifier = ">=5" },\n',
        ),
    )

    check = lock_check(load_project(project))

    assert check.ok, (
        "the same distribution under two separators must not read as drift; "
        f"missing={check.missing} extra={check.extra}"
    )


def test_project_versions_are_reported_on_both_sides(tmp_path: Path) -> None:
    """The verdict carries the root version each file records.

    A regenerated lock that changed nothing but the project's own version is a
    legitimate commit, and having both sides in the record is what lets a
    reader tell that apart from a change in the resolved set.
    """
    project = write_project(tmp_path / "versioned", version="1.2.3")

    check = lock_check(load_project(project))

    assert check.manifest_version == "1.2.3", (
        "the manifest's own version must be read from [project]"
    )
    assert check.locked_version == "1.2.3", (
        "the lock's version for the root package must match it"
    )


def test_missing_project_files_are_reported_as_unreadable(tmp_path: Path) -> None:
    """A project without a lock is an error, not a silent pass."""
    (tmp_path / "incomplete").mkdir()

    with pytest.raises(ToolchainReportError, match="incomplete"):
        load_project(tmp_path / "incomplete")


def test_unparseable_manifest_is_reported_as_unreadable(tmp_path: Path) -> None:
    """A manifest that is not TOML is an error, not a resolution failure."""
    project = write_project(tmp_path / "broken")
    (project / "pyproject.toml").write_text("this is not = = toml", encoding="utf-8")

    with pytest.raises(ToolchainReportError, match="could not be parsed"):
        load_project(project)


def test_missing_file_digest_is_absent_rather_than_fatal(tmp_path: Path) -> None:
    """A digest of a file that is not there is ``None``, not an exception.

    The probe records a project's digests beside its versions, and a probe
    that lost its whole record because one file was unreadable would be worse
    than one that reports the absence.
    """
    assert file_digest(tmp_path / "absent.toml") is None, (
        "an unreadable file must be reported as absent, not raised"
    )

    (tmp_path / "present.toml").write_text("key = 1\n", encoding="utf-8")

    digest = file_digest(tmp_path / "present.toml")
    assert digest is not None, "a readable file must produce a digest"
    assert len(digest) == 24, "the digest is 12 bytes rendered as hex"


def test_an_unreadable_file_is_a_fault_not_an_absence(tmp_path: Path) -> None:
    """Only a missing file digests to ``None``; any other read failure raises.

    A directory where the lock belongs cannot be read as a file. Reporting it
    as an absent lock would tell the reader the run had no lock, when the host
    is what failed.
    """
    unreadable = tmp_path / "uv.lock"
    unreadable.mkdir()

    with pytest.raises(ToolchainReportError, match="cannot read"):
        file_digest(unreadable)
