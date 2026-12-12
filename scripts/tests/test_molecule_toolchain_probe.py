"""Tests for the environment probe and its resolution fingerprint.

A probe's value is that its readings are checkable, so the tests that matter
are the ones that would catch a reading that describes something other than
the environment it claims: a fingerprint that does not move when a version
does, a listing so short that truncation would look like agreement, and a
lock verdict that would pass for an environment the lock never described.

The readings the record is assembled from — which program was run, and for
which banner — are tested beside the module that takes them, in
``test_molecule_toolchain_versions.py``. What is pinned here is the shape of
the record itself.
"""

from __future__ import annotations

import sys
from pathlib import Path

from molecule_toolchain_fixtures import (
    write_project,
    write_project_for_this_interpreter,
)
from molecule_toolchain_observation import probe_record
from molecule_toolchain_probe import (
    DistributionReading,
    LockAgreement,
    ProbeSubject,
    fingerprint,
    lock_agreement,
)


def test_fingerprint_ignores_order_and_detects_version_change() -> None:
    """The fingerprint identifies a version set, not a listing order."""
    readings = [
        DistributionReading(name="Alpha", version="1.0"),
        DistributionReading(name="beta", version="2.0"),
    ]
    reordered = list(reversed(readings))
    bumped = [
        DistributionReading(name="Alpha", version="1.0"),
        DistributionReading(name="beta", version="2.1"),
    ]

    assert fingerprint(readings) == fingerprint(reordered), (
        "the same versions in another order are the same resolution"
    )
    assert fingerprint(readings) != fingerprint(bumped), (
        "a changed version must change the fingerprint"
    )


def test_fingerprint_is_insensitive_to_name_spelling() -> None:
    """Distribution name spelling is not part of a resolution's identity.

    PEP 503 makes ``ruamel.yaml``, ``ruamel_yaml`` and ``ruamel-yaml`` one
    project, and the installed metadata and the lock do not always agree on
    which spelling they use. A fingerprint that folded only case, or only
    underscores, would report one environment as two resolutions — the
    recorded name varies while the libraries installed do not.
    """
    canonical = fingerprint([DistributionReading(name="Ruamel-YAML", version="0.18.6")])

    for spelling in ("ruamel-yaml", "ruamel.yaml", "ruamel_yaml", "RUAMEL.YAML"):
        assert fingerprint([DistributionReading(name=spelling, version="0.18.6")]) == (
            canonical
        ), f"{spelling!r} names the same distribution as 'Ruamel-YAML'"


def test_probe_records_the_running_interpreter_and_programs(tmp_path: Path) -> None:
    """A probe describes this environment, and says which commands it ran."""
    project = write_project(tmp_path / "probed")

    record = probe_record(
        label="molecule",
        project=project,
        extra="podman",
        subject=ProbeSubject(
            programs=("python3",),
            command=(sys.executable, "-c", "print('probe')"),
            limit=5,
        ),
    )

    assert record["context"] == "molecule", "the label must name the record"
    assert record["python"]["executable"] == sys.executable, (
        "the recorded interpreter must be the one that ran the probe"
    )
    assert record["programs"][0]["program"] == "python3", (
        "every requested program must appear under its own name"
    )
    assert record["project"]["extra"] == "podman", (
        "the selected driver extra must be recorded, since it selects the plugin"
    )
    assert record["project"]["lock"], "the lock digest must be recorded"
    assert record["project"]["path"] == str(project.resolve()), (
        "the project must be recorded by an absolute path, since recipes cd"
    )
    assert record["command"]["status"] == 0, "a successful command reports zero"
    assert record["command"]["stdout"] == "probe", (
        "the command's first output line must be captured"
    )
    assert len(record["packages"]) <= 5, "the limit must bound the reported set"
    assert record["package_count"] >= len(record["packages"]), (
        "the count must describe the environment, not the truncated listing"
    )
    assert record["started"] <= record["finished"], (
        "the record must carry the interval it was taken over, so a reader can "
        "tell when in the run the reading describes"
    )


def test_probe_omits_the_command_when_none_is_given() -> None:
    """A bare probe records no command rather than an empty one."""
    record = probe_record(
        label="bare",
        project=None,
        extra=None,
        subject=ProbeSubject(programs=(), command=(), limit=1),
    )

    assert record["command"] is None, "an unrun command must be null, not empty"
    assert "project" not in record, "a project section implies a project was named"


def test_probe_records_a_missing_program_rather_than_failing() -> None:
    """An unresolvable program is an absent path, not a lost record.

    The probe has to stay usable on a host where one tool in the set is not
    installed, otherwise a single absent binary would remove the whole
    environment description from the run's evidence.
    """
    record = probe_record(
        label="absent",
        project=None,
        extra=None,
        subject=ProbeSubject(
            programs=("molecule-does-not-exist",),
            command=(),
            limit=1,
        ),
    )

    assert record["programs"] == [
        {"program": "molecule-does-not-exist", "path": None}
    ], "an absent program must still be named, with no path"
    assert record["fingerprint"], "the record still describes the environment"


def test_probe_records_a_failing_command_rather_than_raising() -> None:
    """A command that exits non-zero is recorded with its status."""
    record = probe_record(
        label="failing",
        project=None,
        extra=None,
        subject=ProbeSubject(
            programs=(),
            command=(sys.executable, "-c", "import sys; sys.exit(3)"),
            limit=1,
        ),
    )

    assert record["command"]["status"] == 3, "the exit status must be recorded"
    assert not record["command"]["stdout"], "a silent command reports no output"


def test_lock_agreement_accepts_an_installed_set_the_lock_names(
    tmp_path: Path,
) -> None:
    """A resolution that came from the lock corroborates it.

    The lock fixture also carries an entry (``PyYAML``) that the tests never
    install, because a uv lock holds versions for other interpreters and other
    extras. That entry must not be reported: absence is the ordinary case, and
    reporting it would make every probe a false alarm.
    """
    project = write_project(tmp_path / "agrees")
    readings = [DistributionReading(name="ansible-core", version="2.20.5")]

    agreement = lock_agreement(project, readings)

    assert agreement.ok, (
        f"an installed set the lock names must agree; missing={agreement.missing} "
        f"mismatched={agreement.mismatched}"
    )
    assert agreement.checked == 1, "the count must describe the readings compared"
    assert agreement.missing == (), "nothing installed was absent from the lock"
    assert agreement.mismatched == (), "no version differed"


def test_lock_agreement_reports_a_version_the_lock_does_not_name(
    tmp_path: Path,
) -> None:
    """A distribution at another version is a mismatch, not an unknown name.

    This is what a stale sync produces, so it is kept apart from a name the
    lock has never heard of: the two need different repairs.
    """
    project = write_project(tmp_path / "mismatch")
    readings = [DistributionReading(name="ansible-core", version="2.21.0")]

    agreement = lock_agreement(project, readings)

    assert not agreement.ok, "a version the lock does not name must not agree"
    assert agreement.mismatched == ("ansible-core 2.21.0!=2.20.5",), (
        f"the differing version must be named on both sides; got {agreement}"
    )
    assert agreement.missing == (), "the name is in the lock, only its version differs"


def test_lock_agreement_reports_a_distribution_the_lock_never_names(
    tmp_path: Path,
) -> None:
    """A package the lock has never heard of is reported as absent from it."""
    project = write_project(tmp_path / "extra-package")
    readings = [DistributionReading(name="hand-installed", version="1.0")]

    agreement = lock_agreement(project, readings)

    assert not agreement.ok, "an unknown package must not agree with the lock"
    assert agreement.missing == ("hand-installed",), (
        f"the unknown name must be reported; got {agreement.missing}"
    )
    assert agreement.mismatched == (), "an unknown name has no locked version to differ"


def test_lock_agreement_normalizes_names_before_comparing(tmp_path: Path) -> None:
    """The lock and the installed metadata may spell one project differently.

    Installed metadata reports ``pyyaml`` where the lock records ``PyYAML``.
    Comparing the spellings directly would report a package that is present and
    at the locked version as absent, which is a false alarm about the very
    thing this check exists to establish.
    """
    project = write_project(tmp_path / "spelling")
    readings = [DistributionReading(name="pyyaml", version="6.0.3")]

    agreement = lock_agreement(project, readings)

    assert agreement.ok, (
        f"a name recorded under another spelling must still corroborate; "
        f"missing={agreement.missing}"
    )


def test_lock_agreement_reports_every_difference_rather_than_the_first(
    tmp_path: Path,
) -> None:
    """Both divergence kinds are reported together, and in a stable order.

    A reader repairing a broken environment needs the whole list: reporting one
    difference would have them re-run the gate once per package.
    """
    project = write_project(tmp_path / "both")
    readings = [
        DistributionReading(name="zeta-package", version="1.0"),
        DistributionReading(name="ansible-core", version="2.21.0"),
        DistributionReading(name="alpha-package", version="1.0"),
    ]

    agreement = lock_agreement(project, readings)

    assert agreement.checked == 3, "every reading must be compared"
    assert agreement.mismatched == ("ansible-core 2.21.0!=2.20.5",), (
        f"the differing version must be reported; got {agreement.mismatched}"
    )
    assert agreement.missing == ("alpha-package", "zeta-package"), (
        f"every unknown package must be reported, sorted; got {agreement.missing}"
    )
    assert isinstance(agreement, LockAgreement), (
        "the verdict must be the named tuple callers destructure"
    )


def test_probe_corroborates_the_environment_it_actually_ran_in(
    tmp_path: Path,
) -> None:
    """A probe through a project says whether its environment came from the lock.

    The fingerprint alone answers "were these the same libraries"; the record
    below answers "was this the locked set". A run through the wrong project
    would produce a coherent fingerprint the lock never described, so the two
    readings are journalled side by side. Here the lock is written to name the
    running interpreter's own distributions, so a false negative would show up
    as a report that the environment did not come from a lock built from it.
    """
    project = write_project_for_this_interpreter(tmp_path / "corroborated")

    record = probe_record(
        label="molecule",
        project=project,
        extra="podman",
        subject=ProbeSubject(programs=(), command=(), limit=100_000),
    )

    agreement = record["lock_agreement"]
    assert agreement["checked"] == len(record["packages"]), (
        "every reading the record lists must be compared against the lock"
    )
    assert agreement["ok"], (
        f"a lock naming this interpreter's own distributions must corroborate; "
        f"missing={agreement['missing']} mismatched={agreement['mismatched']}"
    )
    assert isinstance(agreement["ok"], bool), (
        "the verdict must be a JSON boolean, not a stringified one"
    )


def test_probe_reports_the_whole_fingerprint_not_the_reported_subset() -> None:
    """Truncating the listing must not truncate the identity.

    The ``packages`` list is bounded so a record stays readable, but the
    fingerprint is what two runs are compared by, so it must cover the whole
    environment.
    """
    bounded = probe_record(
        label="bounded",
        project=None,
        extra=None,
        subject=ProbeSubject(programs=(), command=(), limit=1),
    )
    unbounded = probe_record(
        label="unbounded",
        project=None,
        extra=None,
        subject=ProbeSubject(programs=(), command=(), limit=10_000),
    )

    assert len(bounded["packages"]) < len(unbounded["packages"]), (
        "the limit must actually truncate the listing for this test to mean"
    )
    assert bounded["fingerprint"] == unbounded["fingerprint"], (
        "the fingerprint must describe the environment, not the reported subset"
    )
