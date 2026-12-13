"""Unit tests for the batched Rocky repository rewrite fixture module.

The tests run the real module entry point against a temporary repository
directory and a temporary container marker, so no system file is touched.
"""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    molecule_rocky_repo_rewrite as rewrite,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_equal,
    assert_is,
    assert_module_fails,
    run_module,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

SAMPLE = """\
[baseos]
mirrorlist=https://mirrors.rockylinux.org/mirrorlist?repo=BaseOS
#baseurl=https://dl.rockylinux.org/BaseOS/os/
gpgcheck=1
"""

REWRITTEN = """\
[baseos]
#mirrorlist=https://mirrors.rockylinux.org/mirrorlist?repo=BaseOS
baseurl=https://dl.rockylinux.org/BaseOS/os/
gpgcheck=1
"""

SUBSTITUTIONS = [
    {"regexp": "^mirrorlist=", "replace": "#mirrorlist="},
    {"regexp": "^#baseurl=", "replace": "baseurl="},
]


@pytest.fixture
def repo_dir(tmp_path: Path) -> Path:
    """Return a repository directory with two Rocky files and bystanders."""
    directory = tmp_path / "yum.repos.d"
    directory.mkdir()
    for name in ("rocky.repo", "rocky-extras.repo"):
        (directory / name).write_text(SAMPLE, encoding="utf-8")
    (directory / "other.repo").write_text(SAMPLE, encoding="utf-8")
    (directory / "rocky-dir.repo").mkdir()
    return directory


def _args(repo_dir: Path, marker: Path, **extra: object) -> dict[str, object]:
    """Build module arguments for the fixture directory."""
    return {
        "directory": str(repo_dir),
        "substitutions": SUBSTITUTIONS,
        "container_markers": [str(marker)],
        **extra,
    }


@pytest.fixture
def marker(tmp_path: Path) -> Path:
    """Return a container marker that exists."""
    path = tmp_path / ".containerenv"
    path.write_text("", encoding="utf-8")
    return path


def test_rewrites_every_matching_file_in_one_run(repo_dir: Path, marker: Path) -> None:
    """Apply both substitutions to each Rocky file and leave other files alone."""
    result = run_module(rewrite, _args(repo_dir, marker))

    assert_is(result["changed"], True, "the files were rewritten")
    assert_equal(
        [
            (entry["path"].rsplit("/", 1)[-1], entry["replacements"])
            for entry in result["files"]
        ],
        [("rocky-extras.repo", [1, 1]), ("rocky.repo", [1, 1])],
        "files are reported in name order with per-substitution counts",
    )
    for name in ("rocky.repo", "rocky-extras.repo"):
        assert_equal((repo_dir / name).read_text(encoding="utf-8"), REWRITTEN, name)
    assert_equal(
        (repo_dir / "other.repo").read_text(encoding="utf-8"),
        SAMPLE,
        "a file outside the patterns is untouched",
    )


def test_second_run_changes_nothing(repo_dir: Path, marker: Path) -> None:
    """Report no change once the files are already rewritten."""
    run_module(rewrite, _args(repo_dir, marker))

    result = run_module(rewrite, _args(repo_dir, marker))

    assert_is(result["changed"], False, "idempotent")
    assert_equal(
        [entry["changed"] for entry in result["files"]], [False, False], "no rewrite"
    )


def test_check_mode_reports_without_writing(repo_dir: Path, marker: Path) -> None:
    """Plan the rewrite in check mode and leave every file as it was."""
    result = run_module(rewrite, _args(repo_dir, marker, _ansible_check_mode=True))

    assert_is(result["changed"], True, "check mode reports the pending change")
    assert_equal(
        (repo_dir / "rocky.repo").read_text(encoding="utf-8"), SAMPLE, "no write"
    )


def test_mode_is_kept_and_no_staging_file_is_left(repo_dir: Path, marker: Path) -> None:
    """Keep the file mode and leave only the repository files behind."""
    (repo_dir / "rocky.repo").chmod(0o640)

    run_module(rewrite, _args(repo_dir, marker))

    assert_equal(
        oct((repo_dir / "rocky.repo").stat().st_mode & 0o777), "0o640", "mode kept"
    )
    assert_equal(
        sorted(path.name for path in repo_dir.iterdir()),
        ["other.repo", "rocky-dir.repo", "rocky-extras.repo", "rocky.repo"],
        "no staged file remains",
    )


def test_group_references_and_custom_patterns(repo_dir: Path, marker: Path) -> None:
    """Expand back-references and honour the pattern list."""
    result = run_module(
        rewrite,
        {
            "directory": str(repo_dir),
            "patterns": ["other.repo"],
            "substitutions": [{"regexp": "^(gpgcheck)=1$", "replace": r"\1=0"}],
            "container_markers": [str(marker)],
        },
    )

    assert_equal(len(result["files"]), 1, "only the named file matches")
    assert "gpgcheck=0" in (repo_dir / "other.repo").read_text(encoding="utf-8"), (
        "the group reference expands"
    )


def test_missing_directory_matches_nothing(tmp_path: Path, marker: Path) -> None:
    """Treat an absent repository directory as having no files."""
    result = run_module(rewrite, _args(tmp_path / "absent", marker))

    assert_is(result["changed"], False, "nothing to rewrite")
    assert_equal(result["files"], [], "no files")


def test_refuses_to_run_outside_a_container(repo_dir: Path, tmp_path: Path) -> None:
    """Fail, and touch nothing, when no container marker exists."""
    assert_module_fails(
        rewrite,
        _args(repo_dir, tmp_path / "no-such-marker"),
        "runs only inside a container",
    )
    assert_equal(
        (repo_dir / "rocky.repo").read_text(encoding="utf-8"), SAMPLE, "untouched"
    )


def test_invalid_regexp_fails_before_any_write(repo_dir: Path, marker: Path) -> None:
    """Reject an invalid pattern without changing any file."""
    assert_module_fails(
        rewrite,
        _args(repo_dir, marker, substitutions=[{"regexp": "(", "replace": ""}]),
        "Invalid substitution regexp",
    )
    assert_equal(
        (repo_dir / "rocky.repo").read_text(encoding="utf-8"), SAMPLE, "untouched"
    )


TWO_SECTIONS = SAMPLE + "\n" + SAMPLE.replace("baseos", "appstream")


def test_counts_every_match_across_sections(repo_dir: Path, marker: Path) -> None:
    """Rewrite each section of a file and count every match, not one per file."""
    (repo_dir / "rocky.repo").write_text(TWO_SECTIONS, encoding="utf-8")

    result = run_module(rewrite, _args(repo_dir, marker))

    entry = next(
        item for item in result["files"] if item["path"].endswith("/rocky.repo")
    )
    assert_equal(entry["replacements"], [2, 2], "both sections match both lines")
    text = (repo_dir / "rocky.repo").read_text(encoding="utf-8")
    assert_equal(text.count("\n#mirrorlist="), 2, "both mirrorlists are commented")
    assert_equal(text.count("\nbaseurl="), 2, "both baseurls are enabled")
    assert_equal(
        text.count("\nmirrorlist=") + text.count("\n#baseurl="),
        0,
        "no original line survives",
    )


def test_failure_reports_the_files_already_rewritten(
    repo_dir: Path, marker: Path
) -> None:
    """Keep the first file's outcome when a later file cannot be decoded."""
    (repo_dir / "rocky.repo").write_bytes(b"\xff\xfe not utf-8")

    payload = assert_module_fails(rewrite, _args(repo_dir, marker), "rocky.repo")

    assert_is(payload["changed"], True, "the earlier rewrite is reported as a change")
    assert_equal(
        [
            (entry["path"].rsplit("/", 1)[-1], entry["changed"])
            for entry in payload["files"]
        ],
        [("rocky-extras.repo", True)],
        "the completed file stays in the report",
    )
    assert_equal(
        (repo_dir / "rocky-extras.repo").read_text(encoding="utf-8"),
        REWRITTEN,
        "the earlier file really was rewritten",
    )


def test_unequal_counts_are_reported_per_substitution_in_order(
    repo_dir: Path, marker: Path
) -> None:
    """Report each substitution's own match count, not a shared or constant one."""
    (repo_dir / "rocky.repo").write_text(
        TWO_SECTIONS + "mirrorlist=https://example.invalid/third\n", encoding="utf-8"
    )

    result = run_module(rewrite, _args(repo_dir, marker))

    entry = next(
        item for item in result["files"] if item["path"].endswith("/rocky.repo")
    )
    assert_equal(entry["replacements"], [3, 2], "three mirrorlists, two baseurls")


def test_valid_substitution_before_an_invalid_one_reads_and_changes_nothing(
    repo_dir: Path, marker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Compile every regexp before reading a file, whatever its position."""
    reads: list[str] = []
    real_open = type(repo_dir).open

    def spy(self: Path, *args: object, **kwargs: object) -> typ.IO[typ.Any]:
        """Record each file read, then read it normally."""
        reads.append(self.name)
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(type(repo_dir), "open", spy)
    substitutions = [*SUBSTITUTIONS, {"regexp": "(", "replace": ""}]

    payload = assert_module_fails(
        rewrite,
        _args(repo_dir, marker, substitutions=substitutions),
        "Invalid substitution regexp",
    )

    assert_is("files" in payload, False, "no file was processed")
    assert_equal(reads, [], "no repository file was read before the failure")
    for name in ("rocky.repo", "rocky-extras.repo"):
        assert_equal(
            (repo_dir / name).read_text(encoding="utf-8"), SAMPLE, f"{name} untouched"
        )


def test_read_error_is_reported_with_the_earlier_files(
    repo_dir: Path, marker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail on an unreadable file and keep the file rewritten before it."""
    real_open = type(repo_dir).open

    def read(self: Path, *args: object, **kwargs: object) -> typ.IO[typ.Any]:
        """Refuse to read one file, and read the others normally."""
        if self.name == "rocky.repo":
            message = "Input/output error"
            raise OSError(message)
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(type(repo_dir), "open", read)

    payload = assert_module_fails(rewrite, _args(repo_dir, marker), "rocky.repo")

    assert_equal(
        [entry["path"].rsplit("/", 1)[-1] for entry in payload["files"]],
        ["rocky-extras.repo"],
        "only the completed file is reported",
    )
    assert_is(payload["changed"], True, "the earlier rewrite is a change")


@pytest.mark.parametrize("failing", ["iterdir", "lstat"])
def test_listing_error_is_reported_as_a_failure_with_no_files(
    repo_dir: Path,
    marker: Path,
    monkeypatch: pytest.MonkeyPatch,
    failing: str,
) -> None:
    """Fail with a message naming the directory when it cannot be enumerated."""

    def refuse(self: Path, *args: object, **kwargs: object) -> typ.NoReturn:
        """Fail as a directory with no read permission would."""
        del self, args, kwargs
        message = "Permission denied"
        raise PermissionError(message)

    monkeypatch.setattr(type(repo_dir), failing, refuse)

    payload = assert_module_fails(
        rewrite, _args(repo_dir, marker), "Cannot list Rocky repository directory"
    )

    assert_equal(payload["files"], [], "nothing was rewritten before the failure")
    assert_is(payload["changed"], False, "a failed listing changes nothing")


def test_failed_move_keeps_the_original_and_removes_the_staged_file(
    repo_dir: Path, marker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Leave the repository file intact when the atomic replace fails."""

    def refuse(_self: object, _target: object) -> None:
        """Fail the move into place."""
        message = "Read-only file system"
        raise OSError(message)

    monkeypatch.setattr(type(repo_dir), "replace", refuse)

    payload = assert_module_fails(
        rewrite, _args(repo_dir, marker), "Read-only file system"
    )

    assert_equal(payload["files"], [], "no file completed")
    assert_is(payload["changed"], False, "nothing changed")
    assert_equal(
        (repo_dir / "rocky-extras.repo").read_text(encoding="utf-8"),
        SAMPLE,
        "the original is intact",
    )
    assert_equal(
        sorted(path.name for path in repo_dir.iterdir()),
        ["other.repo", "rocky-dir.repo", "rocky-extras.repo", "rocky.repo"],
        "no staged file remains",
    )


def test_carriage_returns_reach_the_regexp_and_survive_the_write(
    repo_dir: Path, marker: Path
) -> None:
    """Match a CRLF line ending as written and keep every other CRLF intact."""
    path = repo_dir / "rocky.repo"
    path.write_bytes(b"[baseos]\r\nname=Rocky\r\nenabled=1\r\n")

    result = run_module(
        rewrite,
        _args(
            repo_dir,
            marker,
            substitutions=[{"regexp": r"^enabled=1\r$", "replace": "enabled=0\r"}],
        ),
    )

    entry = next(
        item for item in result["files"] if item["path"].endswith("/rocky.repo")
    )
    assert_equal(entry["replacements"], [1], "the CR before the line end matched")
    assert_equal(
        path.read_bytes(),
        b"[baseos]\r\nname=Rocky\r\nenabled=0\r\n",
        "only the matched text changed and no CRLF became LF",
    )
