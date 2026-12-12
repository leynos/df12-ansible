"""Tests for the image-pull measurement and the store it drives.

The measurement decides what is pulled, in what order and how each pull is
timed; the store decides how Podman is reached. The failures driven here are a
reading taken before the pulls finish, a pull that reports success while
leaving nothing behind, a listing that cannot be read, and an invocation that
stops making progress. The command itself is run against a real child process,
so the subprocess path is proven rather than described.
"""

from __future__ import annotations

import itertools
import json
import stat
import typing as typ

import pytest
from ci_image_identity import IMAGE_IDENTITIES_FILENAME
from ci_image_store import main, measure_pulls
from ci_image_store_fixtures import (
    MEBIBYTE,
    ROCKY,
    ROCKY_INIT,
    FakeStore,
    fake_podman,
    write_scenario,
)
from ci_podman_store import PodmanError, PodmanImageStore
from ci_pull_report import StoreReading

if typ.TYPE_CHECKING:
    from pathlib import Path

    from syrupy.assertion import SnapshotAssertion


class TestMeasurement:
    """Timing the pulls and reading the store."""

    def test_each_image_is_pulled_once_and_timed_on_its_own(self) -> None:
        """A single figure for both images cannot be compared with an archive.

        The clock advances by a different amount across each pull, so a
        reading that timed the whole step would report the same number twice.
        """
        clock = iter([0.0, 2.5, 10.0, 17.5]).__next__
        store = FakeStore({ROCKY: MEBIBYTE, ROCKY_INIT: 2 * MEBIBYTE})
        measurement = measure_pulls([ROCKY, ROCKY_INIT], store, clock)
        assert store.pulled == (ROCKY, ROCKY_INIT), (
            "each image is pulled once, in order"
        )
        assert [pull.seconds for pull in measurement.pulls] == [2.5, 7.5], (
            "each pull is timed across its own invocation, and the time "
            "between them belongs to neither"
        )
        assert [pull.size_bytes for pull in measurement.pulls] == [
            MEBIBYTE,
            2 * MEBIBYTE,
        ], "each pull carries the size the store reports for that image"
        assert [pull.image_id for pull in measurement.pulls] == [
            f"{1:064x}",
            f"{2:064x}",
        ], "each pull carries the immutable image ID from that same listing"
        assert all(pull.digest for pull in measurement.pulls), (
            "registry digests remain attached when Podman reports them"
        )

    def test_the_store_is_read_once_after_every_pull(self) -> None:
        """The reading describes the state the scenarios start from.

        A listing taken between pulls would report the store as smaller than
        the scenarios find it, which is the figure an archive is compared
        against.
        """
        store = FakeStore({ROCKY: MEBIBYTE, ROCKY_INIT: MEBIBYTE})
        measurement = measure_pulls(
            [ROCKY, ROCKY_INIT], store, itertools.count().__next__
        )
        assert store.listings == 1, "the store is listed once"
        assert store.pulls_at_listing == 2, "the listing follows every pull"
        assert measurement.store == StoreReading(images=2, size_bytes=2 * MEBIBYTE), (
            "the reading totals every reference the store holds"
        )

    def test_an_image_absent_after_its_pull_is_refused(self) -> None:
        """A pull that leaves nothing behind must not report a zero-byte image."""
        store = FakeStore({ROCKY: MEBIBYTE})
        with pytest.raises(PodmanError, match="absent from the store"):
            measure_pulls([ROCKY, ROCKY_INIT], store, itertools.count().__next__)


class TestCommand:
    """Running the command against a real child process."""

    def test_the_measurement_reaches_stdout_and_the_step_summary(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        snapshot: SnapshotAssertion,
    ) -> None:
        """The workflow reads the figure from the summary page.

        Driving the real subprocess path proves the listing is parsed as
        Podman prints it, which a fake store cannot show.
        """
        tree = tmp_path / "ansible"
        write_scenario(tree, "packages", [ROCKY])
        listing = json.dumps([
            {
                "Id": f"{1:064x}",
                "Digest": f"sha256:{1:064x}",
                "Names": [ROCKY],
                "Size": 251 * MEBIBYTE,
            }
        ])
        podman = fake_podman(tmp_path / "podman", listing)
        summary = tmp_path / "summary.md"
        identities = tmp_path / "logs" / IMAGE_IDENTITIES_FILENAME
        status = main([
            "pull",
            "--scenario-root",
            str(tree),
            "--podman",
            str(podman),
            "--summary",
            str(summary),
            "--identity-output",
            str(identities),
        ])
        assert status == 0, "a successful measurement exits zero"
        assert f"image pull: {ROCKY}" in capsys.readouterr().out, (
            "the figure is printed for the step log"
        )
        assert "### Molecule image pull" in summary.read_text(encoding="utf-8"), (
            "the figure reaches the run's summary page under its own heading"
        )
        retained = json.loads(identities.read_text(encoding="utf-8"))
        assert set(retained["images"]) == {ROCKY}, (
            "the sidecar identifies the image declared by the scenario"
        )
        assert retained == snapshot(name="retained-image-identities"), (
            "the resolved image identity is retained beside the scenario logs"
        )

    def test_missing_identity_is_retained_as_unavailable(self, tmp_path: Path) -> None:
        """A missing Podman identity must not look like a measured one."""
        tree = tmp_path / "ansible"
        write_scenario(tree, "packages", [ROCKY])
        listing = json.dumps([{"Names": [ROCKY], "Size": MEBIBYTE}])
        podman = fake_podman(tmp_path / "podman", listing)
        identities = tmp_path / "logs" / IMAGE_IDENTITIES_FILENAME
        status = main([
            "pull",
            "--scenario-root",
            str(tree),
            "--podman",
            str(podman),
            "--identity-output",
            str(identities),
        ])

        assert status == 0, "an unavailable identity does not fail image pulling"
        assert json.loads(identities.read_text(encoding="utf-8"))["images"] == {
            ROCKY: {"id": "unavailable", "digest": "unavailable"}
        }, "the retained record must make missing identity explicit"

    def test_an_unwritable_identity_record_stops_the_lane(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The required identity evidence must not silently disappear."""
        tree = tmp_path / "ansible"
        write_scenario(tree, "packages", [ROCKY])
        listing = json.dumps([{"Names": [ROCKY], "Size": MEBIBYTE}])
        podman = fake_podman(tmp_path / "podman", listing)
        blocked = tmp_path / "blocked"
        blocked.write_text("not a directory", encoding="utf-8")
        status = main([
            "pull",
            "--scenario-root",
            str(tree),
            "--podman",
            str(podman),
            "--identity-output",
            str(blocked / IMAGE_IDENTITIES_FILENAME),
        ])

        assert status == 1, "an unretained identity record fails the measurement step"
        assert "could not write image identities" in capsys.readouterr().err, (
            "the failure identifies the lost evidence"
        )

    def test_an_unwritable_summary_stops_the_lane_and_names_the_path(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A report that cannot be published is a failure, not a traceback.

        The measurement succeeded and has already been printed, so the only
        thing lost is the summary page. Before the typed boundary, the
        ``OSError`` escaped ``main`` uncaught: the step still failed, but with
        a traceback naming a line number instead of the path it could not
        write.
        """
        tree = tmp_path / "ansible"
        write_scenario(tree, "packages", [ROCKY])
        listing = json.dumps([{"Names": [ROCKY], "Size": MEBIBYTE}])
        podman = fake_podman(tmp_path / "podman", listing)
        # A file where the report's parent directory must be: `mkdir` cannot
        # create it, which is an OSError the write path has to own.
        blocked = tmp_path / "blocked"
        blocked.write_text("not a directory", encoding="utf-8")
        status = main([
            "pull",
            "--scenario-root",
            str(tree),
            "--podman",
            str(podman),
            "--summary",
            str(blocked / "summary.md"),
        ])
        captured = capsys.readouterr()
        assert status == 1, "an unpublishable report exits non-zero"
        assert "could not write the report to" in captured.err, (
            "the error says what failed"
        )
        assert str(blocked / "summary.md") in captured.err, (
            "and names the path it could not write, which a traceback did not"
        )

    def test_a_refused_pull_stops_the_lane_and_names_the_cause(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A failed pull must not read as a run with nothing to pull."""
        tree = tmp_path / "ansible"
        write_scenario(tree, "packages", [ROCKY])
        podman = fake_podman(tmp_path / "podman", "[]", pull_status=125)
        status = main(["pull", "--scenario-root", str(tree), "--podman", str(podman)])
        assert status == 1, "a refused pull exits non-zero"
        assert "pull refused" in capsys.readouterr().err, (
            "Podman's own message must survive into the error"
        )

    @pytest.mark.parametrize(
        ("listing", "expected"),
        [
            ("[]", {}),
            (json.dumps([{"Id": "abc", "Size": 10}]), {}),
            (json.dumps([{"Names": [ROCKY], "Size": 10}]), {ROCKY: 10}),
            (
                json.dumps([{"Names": [ROCKY, "local:tag"], "Size": 10}]),
                {ROCKY: 10, "local:tag": 10},
            ),
        ],
    )
    def test_the_listing_is_read_by_reference(
        self, tmp_path: Path, listing: str, expected: dict[str, int]
    ) -> None:
        """Every named reference is keyed, and an unnamed image is left out.

        An image the store holds under two tags is reachable under both, and
        one left unnamed by a replaced tag has no reference to key it by.
        """
        podman = fake_podman(tmp_path / "podman", listing)
        records = PodmanImageStore(str(podman)).image_records()
        assert {name: record.size_bytes for name, record in records.items()} == (
            expected
        ), "the listing is read by reference, not by position"

    @pytest.mark.parametrize(
        ("entry", "expected_identity"),
        [
            (
                {
                    "Id": f"{7:064x}",
                    "Digest": f"sha256:{8:064x}",
                    "Names": [ROCKY],
                    "Size": 10,
                },
                (f"{7:064x}", f"sha256:{8:064x}"),
            ),
            (
                {
                    "id": f"{9:064x}",
                    "digest": f"sha256:{10:064x}",
                    "names": [ROCKY],
                    "size": 10,
                },
                (f"{9:064x}", f"sha256:{10:064x}"),
            ),
            (
                {
                    "Id": f"{11:064x}".upper(),
                    "Digest": f"sha256:{12:064x}".upper(),
                    "Names": [ROCKY],
                    "Size": 10,
                },
                (f"{11:064x}", f"sha256:{12:064x}"),
            ),
            ({"Names": [ROCKY], "Size": 10}, (None, None)),
        ],
    )
    def test_the_listing_retains_identity_across_podman_field_casing(
        self,
        tmp_path: Path,
        entry: dict[str, object],
        expected_identity: tuple[str | None, str | None],
    ) -> None:
        """Podman versions expose the same JSON fields with different casing."""
        podman = fake_podman(tmp_path / "podman", json.dumps([entry]))

        record = PodmanImageStore(str(podman)).image_records()[ROCKY]

        assert record.image_id == expected_identity[0], "the immutable ID is retained"
        assert record.digest == expected_identity[1], "the registry digest is retained"
        assert record.size_bytes == 10, "identity parsing preserves the size reading"

    @pytest.mark.parametrize(
        ("listing", "message"),
        [
            ("not json", "did not parse"),
            (json.dumps({"Names": []}), "must be a list"),
            (json.dumps(["a string"]), "must be a mapping"),
            (json.dumps([{"Names": [ROCKY], "Size": "251 MB"}]), "no integer size"),
            (json.dumps([{"Names": [ROCKY], "Size": True}]), "no integer size"),
            (json.dumps([{"Id": "abc", "Size": True}]), "no integer size"),
        ],
    )
    def test_an_unreadable_listing_is_refused(
        self, tmp_path: Path, listing: str, message: str
    ) -> None:
        """A listing that cannot be read must not read as an empty store.

        An empty mapping would report every image just pulled as absent, which
        names the wrong fault. A Boolean size is refused for the same reason
        one step removed: read as the integer it subclasses it reports a
        one-byte image, named or not, and the store's total is then short by
        that image with nothing to say so.
        """
        podman = fake_podman(tmp_path / "podman", listing)
        with pytest.raises(PodmanError, match=message):
            PodmanImageStore(str(podman)).image_records()

    def test_output_that_is_not_utf8_is_refused_by_name(self, tmp_path: Path) -> None:
        """A malformed byte from the child must not leave as a traceback.

        `text=True` decodes as UTF-8 inside `subprocess.run`, so the failure
        happens before any of the handlers around the call can see it, and
        `UnicodeDecodeError` is a `ValueError` rather than an `OSError`, so
        none of them would have caught it anyway. Before the boundary existed,
        `main` reported a child's malformed byte as a traceback naming a line
        number in the standard library.
        """
        podman = tmp_path / "podman"
        # Writes a lone 0x80 continuation byte, which cannot begin a UTF-8
        # sequence, straight to the file descriptor so no encoder intervenes.
        podman.write_text(
            "#!/usr/bin/env python3\nimport sys\nsys.stdout.buffer.write(b'\\x80')\n",
            encoding="utf-8",
        )
        podman.chmod(0o755)
        with pytest.raises(PodmanError, match="not valid UTF-8"):
            PodmanImageStore(str(podman)).image_records()

    def test_a_blocked_invocation_is_abandoned(self, tmp_path: Path) -> None:
        """A pull that stops making progress must not spend the job's ceiling.

        Podman's own retries cover a pull that fails, not one that hangs, so
        the bound is the only thing between a blocked request and the
        95-minute ceiling.
        """
        tree = tmp_path / "ansible"
        write_scenario(tree, "packages", [ROCKY])
        podman = tmp_path / "podman"
        podman.write_text(
            "#!/usr/bin/env python3\nimport time\ntime.sleep(30)\n", encoding="utf-8"
        )
        podman.chmod(podman.stat().st_mode | stat.S_IXUSR)
        store = PodmanImageStore(str(podman), timeout_seconds=0.5)
        with pytest.raises(PodmanError, match="made no progress"):
            store.pull(ROCKY)

    def test_an_absent_podman_is_refused_by_name(self, tmp_path: Path) -> None:
        """The lane verifies Podman before this step, so absence means drift."""
        tree = tmp_path / "ansible"
        write_scenario(tree, "packages", [ROCKY])
        status = main([
            "pull",
            "--scenario-root",
            str(tree),
            "--podman",
            str(tmp_path / "absent-podman"),
        ])
        assert status == 1, "an unresolvable command exits non-zero"
