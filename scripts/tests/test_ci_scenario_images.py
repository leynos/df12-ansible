"""Tests for the scenario image discovery and the pull report.

Both are pure functions, over a directory tree and over a set of readings, so
the failures that matter here are the quiet ones: a discovery that misses a
scenario and reports a cheap pull for a lane that pulls more, an image that
reaches Podman in a form it cannot use, and a report that reads as a step which
did not run.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest
from ci_image_store_fixtures import MEBIBYTE, ROCKY, ROCKY_INIT, write_scenario
from ci_platform_policy import ScenarioImageError
from ci_pull_report import ImagePull, StoreReading, render_report
from ci_scenario_images import scenario_images


class TestDiscovery:
    """Finding the images the scenarios run."""

    def test_every_scenario_is_read_and_images_are_deduplicated(
        self, tmp_path: Path
    ) -> None:
        """One image per scenario would under-report a shared base image.

        Scenarios overwhelmingly share one image, so the figure that matters
        is the set, sorted, not the list of declarations.
        """
        write_scenario(tmp_path, "packages", [ROCKY])
        write_scenario(tmp_path, "system", [ROCKY, ROCKY_INIT])
        assert scenario_images(tmp_path) == (ROCKY, ROCKY_INIT), (
            "discovery must return each distinct image once, in a stable order"
        )

    def test_a_collection_scenario_is_found_too(self, tmp_path: Path) -> None:
        """Scenarios nested in a collection are part of the same lane."""
        write_scenario(
            tmp_path / "ansible_collections" / "df12" / "agent_configs" / "roles",
            "goose",
            [ROCKY],
        )
        assert scenario_images(tmp_path) == (ROCKY,), (
            "a scenario under a collection must be discovered"
        )

    def test_a_workflow_named_molecule_is_not_a_scenario(self, tmp_path: Path) -> None:
        """The repository's own workflow file is called ``molecule.yml``.

        Matching it would read a workflow as a scenario and refuse the tree
        for declaring no platforms, so the pattern requires a scenario
        directory under a ``molecule`` directory.
        """
        workflows = tmp_path / ".github" / "workflows"
        workflows.mkdir(parents=True)
        (workflows / "molecule.yml").write_text("---\njobs: {}\n", encoding="utf-8")
        write_scenario(tmp_path, "packages", [ROCKY])
        assert scenario_images(tmp_path) == (ROCKY,), (
            "only scenario configurations may be read"
        )

    def test_an_unreadable_directory_is_refused_rather_than_skipped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A tree the walk cannot finish must fail, not return what it reached.

        ``Path.glob`` swallows the ``PermissionError`` and returns the
        scenarios it could see, so a tree with one unreadable branch reported
        a complete measurement of an incomplete list. Nothing downstream can
        tell that from a tree that genuinely holds fewer scenarios, and the
        measurement exists to be compared between runs. Injecting the error at
        ``os.scandir`` keeps this contract deterministic when tests run as root,
        where permission bits alone cannot deny access.
        """
        write_scenario(tmp_path, "packages", [ROCKY])
        closed = tmp_path / "closed"
        (closed / "molecule" / "hidden").mkdir(parents=True)
        original_scandir = os.scandir

        def fail_closed_directory(
            path: str | os.PathLike[str],
        ) -> object:
            """Raise EACCES when the walk opens the denied branch."""
            if Path(path) == closed:
                raise PermissionError(errno.EACCES, "Permission denied", str(closed))
            return original_scandir(path)

        monkeypatch.setattr(os, "scandir", fail_closed_directory)
        with pytest.raises(ScenarioImageError, match="could not read"):
            scenario_images(tmp_path)

    def test_a_candidate_that_cannot_be_stat_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A directory the walk can list but not stat into must fail too.

        The walk's own handler covers a directory it cannot enter. It does not
        cover the stat on each candidate inside one it can, and that stat's
        `EACCES` happens outside the handler. Before this, such a tree left the reader
        as a bare `OSError`, past the `ScenarioImageError` the function
        documents and past the handler in `main`.

        The failure is injected at ``Path.stat`` rather than through mode bits,
        which do not restrict a root test process.
        """
        write_scenario(tmp_path, "packages", [ROCKY])
        molecule = tmp_path / "blocked" / "molecule"
        (molecule / "rocky10").mkdir(parents=True)
        candidate = molecule / "rocky10" / "molecule.yml"
        original_stat = Path.stat

        def fail_candidate_stat(
            path: Path, *, follow_symlinks: bool = True
        ) -> os.stat_result:
            """Raise EACCES when the walker checks the inaccessible file."""
            if path == candidate:
                raise PermissionError(errno.EACCES, "Permission denied", str(candidate))
            return original_stat(path, follow_symlinks=follow_symlinks)

        monkeypatch.setattr(Path, "stat", fail_candidate_stat)
        with pytest.raises(ScenarioImageError, match="could not read"):
            scenario_images(tmp_path)

    def test_a_candidate_without_a_scenario_file_is_absent(
        self, tmp_path: Path
    ) -> None:
        """Only "no such file" reads as absent, and only a regular file counts.

        A scenario directory holding no `molecule.yml`, and one whose
        `molecule.yml` is a directory, are both skipped rather than refused,
        which is the narrowness half of refusing every other stat failure.
        """
        write_scenario(tmp_path, "packages", [ROCKY])
        (tmp_path / "packages" / "molecule" / "empty").mkdir()
        (tmp_path / "packages" / "molecule" / "odd" / "molecule.yml").mkdir(
            parents=True
        )
        assert scenario_images(tmp_path) == (ROCKY,), (
            "a candidate with no regular molecule.yml must be skipped, not refused"
        )

    def test_a_tree_without_scenarios_is_refused(self, tmp_path: Path) -> None:
        """An empty result would report a lane that pulls as pulling nothing."""
        with pytest.raises(ScenarioImageError, match="no Molecule scenario"):
            scenario_images(tmp_path)

    def test_a_scenario_without_platforms_is_refused(self, tmp_path: Path) -> None:
        """A scenario with no platform runs nothing and is a defect."""
        scenario = tmp_path / "packages" / "molecule" / "rocky10"
        scenario.mkdir(parents=True)
        (scenario / "molecule.yml").write_text(
            "---\ndriver:\n  name: podman\n", "utf-8"
        )
        with pytest.raises(ScenarioImageError, match="declares no platforms"):
            scenario_images(tmp_path)

    def test_a_platform_without_an_image_is_refused(self, tmp_path: Path) -> None:
        """A platform with no image cannot be pulled ahead of the scenario."""
        scenario = tmp_path / "packages" / "molecule" / "rocky10"
        scenario.mkdir(parents=True)
        (scenario / "molecule.yml").write_text(
            "---\nplatforms:\n  - name: instance\n", encoding="utf-8"
        )
        with pytest.raises(ScenarioImageError, match="declares no image"):
            scenario_images(tmp_path)

    def test_a_platform_molecule_would_build_is_refused(self, tmp_path: Path) -> None:
        """A built image is not a pull, and its cost is not in this figure.

        ``pre_build_image: false`` sends Molecule to ``podman build`` inside
        scenario time. Measuring the base image's pull and reporting it as the
        lane's image work would understate exactly the cost this measurement
        exists to separate out.
        """
        scenario = tmp_path / "packages" / "molecule" / "rocky10"
        scenario.mkdir(parents=True)
        (scenario / "molecule.yml").write_text(
            "---\nplatforms:\n  - name: instance\n"
            f"    image: {ROCKY}\n    pre_build_image: false\n",
            encoding="utf-8",
        )
        with pytest.raises(ScenarioImageError, match="declares pre_build_image"):
            scenario_images(tmp_path)

    def test_a_platform_that_omits_the_build_mode_is_refused(
        self, tmp_path: Path
    ) -> None:
        """Silence is not a claim that the image is pre-built.

        What an omitted key defaults to is the driver's business and has
        changed with it, so a platform that leaves it out cannot be read as
        pulled. Every scenario in this repository declares it.
        """
        scenario = tmp_path / "packages" / "molecule" / "rocky10"
        scenario.mkdir(parents=True)
        (scenario / "molecule.yml").write_text(
            f"---\nplatforms:\n  - name: instance\n    image: {ROCKY}\n",
            encoding="utf-8",
        )
        with pytest.raises(ScenarioImageError, match="omits pre_build_image"):
            scenario_images(tmp_path)

    @pytest.mark.parametrize(
        "image",
        [
            "quay.io/rocky:{{ version }}",
            "quay.io/rocky:{% if x %}10{% endif %}",
            "quay.io/rocky:10{# a comment #}",
        ],
    )
    def test_a_templated_image_is_refused(self, tmp_path: Path, image: str) -> None:
        """An unexpanded template cannot be pulled before it is rendered.

        All three opening forms are driven, not the expression alone: a
        statement or a comment leaves a non-empty string that would reach
        Podman as part of the reference, and the registry's complaint about a
        malformed name says nothing about the cause.
        """
        write_scenario(tmp_path, "packages", [image])
        with pytest.raises(ScenarioImageError, match="is templated"):
            scenario_images(tmp_path)

    def test_a_padded_reference_is_the_same_image(self, tmp_path: Path) -> None:
        """Whitespace around a reference is not part of the name.

        Returning it unchanged would hand Podman an invalid reference, and
        would count one image twice when another scenario declares it
        unpadded.
        """
        scenario = tmp_path / "packages" / "molecule" / "rocky10"
        scenario.mkdir(parents=True)
        # Quoted, because YAML strips the padding from a plain scalar and the
        # fixture would then prove nothing.
        (scenario / "molecule.yml").write_text(
            "---\nplatforms:\n  - name: instance\n"
            f'    image: "  {ROCKY}  "\n    pre_build_image: true\n',
            encoding="utf-8",
        )
        write_scenario(tmp_path, "system", [ROCKY])
        assert scenario_images(tmp_path) == (ROCKY,), (
            "a padded declaration is the same image, trimmed"
        )

    def test_an_unparsable_scenario_names_its_path_and_cause(
        self, tmp_path: Path
    ) -> None:
        """A parse failure is a collection failure, not a scenario to skip."""
        scenario = tmp_path / "packages" / "molecule" / "rocky10"
        scenario.mkdir(parents=True)
        (scenario / "molecule.yml").write_text("platforms: [", encoding="utf-8")
        with pytest.raises(ScenarioImageError, match=r"molecule\.yml failed") as raised:
            scenario_images(tmp_path)
        assert raised.value.__cause__ is not None, (
            "the parser's own failure must remain the cause"
        )

    def test_a_scenario_that_is_not_utf8_names_its_path_and_cause(
        self, tmp_path: Path
    ) -> None:
        """A file the reader cannot decode is a collection failure too.

        ``Path.read_text`` raises ``UnicodeDecodeError`` rather than
        ``OSError`` for bytes that are not UTF-8, so a guard naming only
        ``OSError`` lets it out of the discovery unnamed.
        """
        scenario = tmp_path / "packages" / "molecule" / "rocky10"
        scenario.mkdir(parents=True)
        (scenario / "molecule.yml").write_bytes(b"platforms:\n  - image: \xff\xfe\n")
        with pytest.raises(ScenarioImageError, match=r"molecule\.yml failed") as raised:
            scenario_images(tmp_path)
        assert isinstance(raised.value.__cause__, UnicodeDecodeError), (
            "the decoder's own failure must remain the cause"
        )

    def test_this_repository_runs_exactly_the_two_rocky_images(self) -> None:
        """The measurement must cover the images this lane actually pulls.

        A third image added to a scenario without the lane pulling it would
        leave part of the cost inside scenario time again, which is the thing
        this measurement exists to separate.
        """
        root = Path(__file__).resolve().parents[2] / "ansible"
        assert scenario_images(root) == (ROCKY, ROCKY_INIT), (
            "the scenarios run exactly the two pre-built Rocky images"
        )


class TestReport:
    """Rendering the measurement."""

    def test_each_image_and_the_totals_are_reported(self) -> None:
        """The per-image line is what a later run is compared against."""
        report = render_report(
            [
                ImagePull(image=ROCKY, seconds=12.34, size_bytes=251 * MEBIBYTE),
                ImagePull(image=ROCKY_INIT, seconds=7.6, size_bytes=265 * MEBIBYTE),
            ],
            StoreReading(images=2, size_bytes=516 * MEBIBYTE),
        )
        lines = report.splitlines()
        assert lines[0] == f"image pull: {ROCKY} 12.3 s 251.0 MiB", (
            "the first image's time and size are reported on their own line"
        )
        assert lines[1] == f"image pull: {ROCKY_INIT} 7.6 s 265.0 MiB", (
            "so are the second's"
        )
        assert lines[2] == "image pull total: 19.9 s over 2 images", (
            "the total is the sum of the pulls, not the step's own duration"
        )
        assert (
            lines[3] == "image store after the pull: 516.0 MiB across 2 references"
        ), "the store reading follows, which is what an archive is compared with"
        assert len(lines) == 4, "the report says nothing else"

    def test_a_run_that_pulled_nothing_still_reports_its_totals(self) -> None:
        """An empty report would read as a step that did not run."""
        report = render_report([], StoreReading(images=0, size_bytes=0))
        assert "image pull total: 0.0 s over 0 images" in report, (
            "a run that pulled nothing is a finding, not an empty report"
        )
