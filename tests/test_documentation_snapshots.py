"""Contracts for the documentation-snapshot maintenance tool.

``tests/documentation_snapshots.py`` is the command behind ``make
docs-snapshots``, and the gate that keeps committed projections honest. These
tests drive it against a temporary snapshot directory with an injected
renderer, so nothing here reads or writes the repository's own snapshots.

The renderer is injected by patching the name bound inside the module under
test. ``documentation_snapshots`` imports ``render_snapshots`` directly, so
patching ``documentation_projection.render_snapshots`` would not be seen.
"""

from pathlib import Path

import documentation_snapshots
import pytest
from documentation_snapshots import check_snapshots, main, write_snapshots

CURRENT: dict[str, str] = {
    "alpha.md": "# Alpha\n\n## Anchors\n\n- one: present\n",
    "beta.md": "# Beta\n\n## Anchors\n\n- two: present\n",
}


@pytest.fixture
def rendered(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Inject a controlled renderer and return its mutable mapping."""
    snapshots = dict(CURRENT)
    monkeypatch.setattr(
        documentation_snapshots, "render_snapshots", lambda: dict(snapshots)
    )
    return snapshots


@pytest.fixture
def snapshot_dir(tmp_path: Path, rendered: dict[str, str]) -> Path:
    """Return a temporary directory seeded with the rendered snapshots."""
    directory = tmp_path / "__snapshots__"
    directory.mkdir()
    for name, content in rendered.items():
        (directory / name).write_text(content, encoding="utf-8")
    return directory


def test_check_reports_nothing_when_every_snapshot_is_current(
    snapshot_dir: Path,
) -> None:
    """A directory matching the renderer produces no diffs."""
    diffs = check_snapshots(snapshot_dir)

    assert not diffs, f"current snapshots must produce no diagnostics, got {diffs!r}"


def test_check_reports_a_diff_for_a_stale_snapshot(snapshot_dir: Path) -> None:
    """A modified snapshot is reported with a useful unified diff."""
    (snapshot_dir / "alpha.md").write_text(
        "# Alpha\n\n## Anchors\n\n- one: absent\n", encoding="utf-8"
    )

    diffs = check_snapshots(snapshot_dir)

    assert len(diffs) == 1, f"exactly one snapshot is stale, got {diffs!r}"
    assert "alpha.md" in diffs[0], "the diff must name the stale snapshot"
    assert "-- one: absent" in diffs[0], "the diff must show the committed line"
    assert "+- one: present" in diffs[0], "the diff must show the generated line"


def test_check_reports_a_diff_for_a_missing_snapshot(snapshot_dir: Path) -> None:
    """A deleted snapshot is reported rather than silently ignored."""
    (snapshot_dir / "beta.md").unlink()

    diffs = check_snapshots(snapshot_dir)

    assert len(diffs) == 1, f"exactly one snapshot is missing, got {diffs!r}"
    assert "beta.md" in diffs[0], "the diff must name the missing snapshot"
    assert "+# Beta" in diffs[0], "the diff must show the content that would land"


def test_check_reports_stale_and_missing_snapshots_separately(
    snapshot_dir: Path,
) -> None:
    """One stale and one removed snapshot yield one distinct diff each."""
    (snapshot_dir / "alpha.md").write_text("# Alpha\n\ndrifted\n", encoding="utf-8")
    (snapshot_dir / "beta.md").unlink()

    diffs = check_snapshots(snapshot_dir)

    assert len(diffs) == 2, f"both snapshots must be reported, got {diffs!r}"
    named = {name for name in ("alpha.md", "beta.md") if any(name in d for d in diffs)}
    assert named == {"alpha.md", "beta.md"}, (
        f"each affected snapshot must be identified, got {named!r}"
    )


def test_check_detects_an_anchor_that_stopped_matching(
    monkeypatch: pytest.MonkeyPatch, snapshot_dir: Path
) -> None:
    """A contract that stops holding surfaces as a snapshot diff.

    The committed snapshot records an anchor as present. When the underlying
    pattern stops matching the documentation, the regenerated projection
    records it as missing, and the gate must report that rather than pass.
    """
    monkeypatch.setattr(
        documentation_snapshots,
        "render_snapshots",
        lambda: {
            "alpha.md": "# Alpha\n\n## Anchors\n\n- one: missing\n",
            "beta.md": CURRENT["beta.md"],
        },
    )

    diffs = check_snapshots(snapshot_dir)

    assert len(diffs) == 1, f"only the regressed anchor differs, got {diffs!r}"
    assert "alpha.md" in diffs[0], "the diff must name the affected snapshot"
    assert "-- one: present" in diffs[0], "the committed anchor was present"
    assert "+- one: missing" in diffs[0], (
        "a documentation contract that stopped holding must surface as missing"
    )


def test_write_creates_missing_snapshots(snapshot_dir: Path) -> None:
    """A registered snapshot absent from disk is created."""
    (snapshot_dir / "beta.md").unlink()

    updated = write_snapshots(snapshot_dir)

    assert updated == ["beta.md"], f"only the missing snapshot changed, got {updated!r}"
    assert (snapshot_dir / "beta.md").read_text(encoding="utf-8") == CURRENT[
        "beta.md"
    ], "the created snapshot must hold the rendered projection"


def test_write_updates_stale_snapshots(snapshot_dir: Path) -> None:
    """A drifted snapshot is rewritten from the rendered projection."""
    (snapshot_dir / "alpha.md").write_text("# Alpha\n\ndrifted\n", encoding="utf-8")

    updated = write_snapshots(snapshot_dir)

    assert updated == ["alpha.md"], f"only the stale snapshot changed, got {updated!r}"
    assert (snapshot_dir / "alpha.md").read_text(encoding="utf-8") == CURRENT[
        "alpha.md"
    ], "the rewritten snapshot must hold the rendered projection"


def test_write_returns_only_changed_names_and_is_idempotent(snapshot_dir: Path) -> None:
    """Writing reports just the changed names, and a repeat reports none."""
    (snapshot_dir / "alpha.md").write_text("# Alpha\n\ndrifted\n", encoding="utf-8")

    first = write_snapshots(snapshot_dir)
    second = write_snapshots(snapshot_dir)

    assert first == ["alpha.md"], f"beta.md was already current, got {first!r}"
    assert not second, f"a second write must report no changes, got {second!r}"


def test_write_refuses_snapshots_with_unresolved_anchors(
    monkeypatch: pytest.MonkeyPatch, snapshot_dir: Path
) -> None:
    """An unresolved anchor aborts the write before any file is touched."""
    before = {
        path.name: path.read_bytes() for path in sorted(snapshot_dir.glob("*.md"))
    }
    monkeypatch.setattr(
        documentation_snapshots,
        "render_snapshots",
        lambda: {
            "alpha.md": "# Alpha\n\nchanged\n",
            "beta.md": "# Beta\n\n- two: <not found: 'missing anchor'>\n",
        },
    )

    with pytest.raises(ValueError, match=r"beta\.md"):
        write_snapshots(snapshot_dir)

    after = {path.name: path.read_bytes() for path in sorted(snapshot_dir.glob("*.md"))}
    assert after == before, (
        "a rejected render must not partially write the other snapshots"
    )


def test_main_check_succeeds_when_snapshots_are_current(
    monkeypatch: pytest.MonkeyPatch,
    snapshot_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--check`` exits zero and says so when nothing has drifted."""
    monkeypatch.setattr(documentation_snapshots, "SNAPSHOT_DIR", snapshot_dir)

    assert main(["--check"]) == 0, "current snapshots must exit zero"
    assert "current" in capsys.readouterr().out, "the CLI must confirm the clean state"


def test_main_check_fails_with_guidance_when_stale(
    monkeypatch: pytest.MonkeyPatch,
    snapshot_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--check`` exits one and points at the regeneration command."""
    monkeypatch.setattr(documentation_snapshots, "SNAPSHOT_DIR", snapshot_dir)
    (snapshot_dir / "alpha.md").write_text("# Alpha\n\ndrifted\n", encoding="utf-8")

    assert main(["--check"]) == 1, "a stale snapshot must exit non-zero"

    captured = capsys.readouterr()
    assert "alpha.md" in captured.out, "the diff must reach standard output"
    assert "make docs-snapshots" in captured.err, (
        "the CLI must name the regeneration command on standard error"
    )


def test_main_write_updates_snapshots(
    monkeypatch: pytest.MonkeyPatch,
    snapshot_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--write`` exits zero and rewrites the drifted snapshot."""
    monkeypatch.setattr(documentation_snapshots, "SNAPSHOT_DIR", snapshot_dir)
    (snapshot_dir / "alpha.md").write_text("# Alpha\n\ndrifted\n", encoding="utf-8")

    assert main(["--write"]) == 0, "a successful write must exit zero"
    assert (snapshot_dir / "alpha.md").read_text(encoding="utf-8") == CURRENT[
        "alpha.md"
    ], "--write must refresh the drifted snapshot on disk"
    assert "alpha.md" in capsys.readouterr().out, "the CLI must name what it updated"


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param([], id="no-mode"),
        pytest.param(["--check", "--write"], id="both-modes"),
        pytest.param(["--refresh"], id="unknown-flag"),
    ],
)
def test_main_rejects_invalid_argument_combinations(argv: list[str]) -> None:
    """A mode is required, the two modes are exclusive, and flags are closed."""
    with pytest.raises(SystemExit) as excinfo:
        main(argv)

    assert excinfo.value.code == 2, (
        f"argparse must reject {argv!r} with its usage exit code"
    )
