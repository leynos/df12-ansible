"""Expectations for the retained infrastructure fixture experiment.

These helpers assert the observable contract of one experiment phase: an
unchanged rerun preserves the settled fixture, a version change rebuilds only
its own archive, the update scenario restores its outdated seed, and a settled
dry run plans nothing. They take the phases and sequences the experiment
records, so the test module stays focused on driving the scenario.
"""

from __future__ import annotations

import hashlib
import typing as typ

from infra_tools_retained_state import (
    ARCHIVES,
    TOOL_NAMES,
    expected_script,
    recap_counts,
)

if typ.TYPE_CHECKING:
    from infra_tools_retained_molecule import Phase, Sequence
    from infra_tools_retained_state import RootRebuild

OUTDATED_OUTPUTS = {
    "tflint": "TFLint version 0.1.0",
    "conftest": "Conftest: 0.1.0",
}

MALFORMED_ARCHIVES = """
import gzip
import io
import tarfile
import zipfile
from pathlib import Path

root = Path("/opt/infra-tools-fixture")
tflint = (root / "tflint").read_bytes()
with zipfile.ZipFile(root / "tflint.zip", "w") as archive:
    info = zipfile.ZipInfo("tflint")
    info.create_system = 3
    info.external_attr = 0o120777 << 16
    archive.writestr(info, tflint)
conftest = (root / "conftest").read_bytes()
buffer = io.BytesIO()
with tarfile.open(fileobj=buffer, mode="w") as tar:
    info = tarfile.TarInfo("conftest")
    info.size = len(conftest)
    info.mode = 0o755
    tar.addfile(info, io.BytesIO(conftest))
end = 512 + ((len(conftest) + 511) // 512) * 512
(root / "conftest.tar.gz").write_bytes(gzip.compress(buffer.getvalue()[:end]))
"""


DUPLICATE_MEMBER_ARCHIVES = """
import io
import tarfile
import zipfile
from pathlib import Path

root = Path("/opt/infra-tools-fixture")
tflint = (root / "tflint").read_bytes()
with zipfile.ZipFile(root / "tflint.zip", "w") as archive:
    empty = zipfile.ZipInfo("tflint")
    empty.create_system = 3
    empty.external_attr = 0o100755 << 16
    archive.writestr(empty, b"")
    link = zipfile.ZipInfo("tflint")
    link.create_system = 3
    link.external_attr = 0o120777 << 16
    archive.writestr(link, tflint)
conftest = (root / "conftest").read_bytes()
with tarfile.open(root / "conftest.tar.gz", "w:gz") as tar:
    regular = tarfile.TarInfo("conftest")
    regular.size = len(conftest)
    regular.mode = 0o755
    tar.addfile(regular, io.BytesIO(conftest))
    link = tarfile.TarInfo("conftest")
    link.type = tarfile.SYMTYPE
    link.linkname = "/etc/passwd"
    link.mode = 0o777
    tar.addfile(link)
"""


def assert_unchanged_phase(phase: Phase) -> None:
    """Require a forced preparation to preserve the settled pinned fixture.

    Parameters
    ----------
    phase:
        The forced preparation's bracketing observations.

    Raises
    ------
    AssertionError
        If the container changed, the marker is not pinned, an archive or
        executable changed, or a member does not match its executable.
    """
    before, after = phase.before, phase.after
    assert after.container_id == before.container_id, (
        "a forced preparation must not recreate the retained container"
    )
    assert after.sentinel == before.sentinel, (
        "a forced preparation must not touch the retained instance's sentinel"
    )
    assert after.marker == "pinned", (
        f"a settled fixture must keep its pinned marker, got {after.marker!r}"
    )
    assert after.archives == before.archives, (
        "an unchanged rerun must keep every archive's checksum: "
        f"{before.archives} -> {after.archives}"
    )
    assert after.archive_identity == before.archive_identity, (
        "an unchanged rerun must not replace either archive, even with "
        f"identical bytes: {before.archive_identity} -> {after.archive_identity}"
    )
    assert after.tools == before.tools, (
        "a forced preparation must leave the pinned executables installed "
        f"and unchanged: {before.tools} -> {after.tools}"
    )
    for archive in ARCHIVES:
        expected = expected_script(after.tools[archive.member].output)
        assert after.members[archive.name] == expected, (
            f"the {archive.name} member must match its installed executable"
        )
        assert (
            after.member_sha256[archive.name]
            == hashlib.sha256(expected.encode()).hexdigest()
        ), f"the {archive.name} member must hash to its source bytes"


def assert_changed_archive_phase(phase: Phase) -> None:
    """Require only the changed archive to be rebuilt.

    Parameters
    ----------
    phase:
        A version-change phase naming the archive it changed.

    Raises
    ------
    AssertionError
        If the container changed, the named archive kept its bytes, or another
        archive was replaced.
    """
    before, after = phase.before, phase.after
    changed = phase.changed_archive
    assert after.container_id == before.container_id, (
        "a version change must not recreate the retained container"
    )
    for archive in ARCHIVES:
        if archive.name == changed:
            assert after.archives[archive.name] != before.archives[archive.name], (
                f"the changed {archive.name} must be rebuilt"
            )
        else:
            assert after.archives[archive.name] == before.archives[archive.name], (
                f"an unchanged {archive.name} must keep its checksum"
            )
            assert (
                after.archive_identity[archive.name]
                == before.archive_identity[archive.name]
            ), f"an unchanged {archive.name} must not be replaced, even identically"


def assert_changed_member_served(phase: Phase, tool: str, output: str) -> None:
    """Require the rebuilt archive to serve the changed fixture's own bytes.

    Parameters
    ----------
    phase:
        The version-change phase whose rebuilt archive is checked.
    tool:
        Tool name whose archive was rebuilt.
    output:
        Exact version line the rebuilt member must print.

    Raises
    ------
    AssertionError
        If the member's text or digest does not match the expected script.
    """
    archive = next(candidate for candidate in ARCHIVES if candidate.member == tool)
    after = phase.after
    expected = expected_script(output)
    assert after.members[archive.name] == expected, (
        f"the rebuilt {archive.name} must serve the new {tool} script"
    )
    assert (
        after.member_sha256[archive.name]
        == hashlib.sha256(expected.encode()).hexdigest()
    ), f"the rebuilt {archive.name} must hash to its source bytes"


def assert_installed_matches_archive(sequence: Sequence) -> None:
    """Require each installed executable to equal its archive member.

    Parameters
    ----------
    sequence:
        The dry-run, converge and verify sequence that settled the instance.

    Raises
    ------
    AssertionError
        If the marker is not pinned, an executable is missing, or an installed
        digest differs from its archive member.
    """
    settled = sequence.settled
    assert settled.marker == "pinned", "a real convergence must record pinned"
    for archive in ARCHIVES:
        installed = settled.tools[archive.member]
        assert installed.exists, f"the converged {archive.member} must be installed"
        assert installed.sha256 == settled.member_sha256[archive.name], (
            f"the installed {archive.member} must be the archived member's bytes"
        )


def assert_outdated_seed(phase: Phase) -> None:
    """Require the update scenario's deliberate 0.1.0 reseed.

    Parameters
    ----------
    phase:
        The update preparation's bracketing observations.

    Raises
    ------
    AssertionError
        If the container changed, the marker is not outdated, or an executable
        does not report the exact outdated version.
    """
    after = phase.after
    assert after.container_id == phase.before.container_id, (
        "an update preparation must not recreate the retained container"
    )
    assert after.marker == "outdated", (
        f"the update scenario must record the outdated seed, got {after.marker!r}"
    )
    for name in TOOL_NAMES:
        assert after.tools[name].exists, (
            f"the update scenario must reseed the {name} executable"
        )
        assert after.tools[name].output == OUTDATED_OUTPUTS[name], (
            f"the reseeded {name} must report its exact outdated version, "
            f"got {after.tools[name].output!r}"
        )


def assert_spaced_root_unchanged(phase: RootRebuild, root: str) -> None:
    """Require two identical preparations under a spaced root to agree.

    The first preparation builds both archives; the second must accept them
    without replacing either file. Byte equality alone is not enough, because
    a rebuild of the same source produces the same bytes.

    Parameters
    ----------
    phase:
        The two preparations' observations under the overridden root.
    root:
        The overridden fixture root, which contains spaces.

    Raises
    ------
    AssertionError
        If the marker is not pinned, an archive changed, or a staging file
        remained.
    """
    assert phase.marker == "pinned", (
        f"the spaced root must record the pinned pair, got {phase.marker!r}"
    )
    for archive in ARCHIVES:
        first = phase.first[archive.name]
        second = phase.second[archive.name]
        assert first.sha256 == second.sha256, (
            f"an unchanged preparation under {root!r} must keep {archive.name}'s bytes"
        )
        assert first.identity == second.identity, (
            f"an unchanged preparation under {root!r} must not replace "
            f"{archive.name}, even identically: {first.identity} -> {second.identity}"
        )
        assert not phase.staging_present[archive.name], (
            f"a preparation under {root!r} must not leave {archive.staging} behind"
        )


def assert_no_plan(output: str, host: str) -> None:
    """Require a settled dry run to report no failure and no installation.

    Parameters
    ----------
    output:
        Combined dry-run output.
    host:
        Inventory host whose recap line is read.

    Raises
    ------
    AssertionError
        If the output plans an installation, fails a task, or reports a change.
    """
    assert "Would install" not in output, "a settled fixture must not plan an install"
    changed, failed = recap_counts(output, host)
    assert failed == 0, "a settled dry run must not fail a task"
    assert changed == 0, f"a settled dry run must plan no change, got {changed}"
