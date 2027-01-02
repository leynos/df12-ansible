"""The named policy's configuration and the command's report."""

# The refused globs are text to parse; nothing is created at those paths.
# ruff: file-ignore[hardcoded-temp-file]

import os
from pathlib import Path

import pytest
from scratch_sweep import cli, config
from scratch_sweep_support import age, make_tree

pytestmark = pytest.mark.usefixtures("aged_by_mtime")


@pytest.mark.parametrize(
    "line",
    [
        "/ 1",
        "~ 1",
        "~/ 1",
        "/home 1",
        "/tmp 1",
        "relative/dir 1",
        "/tmp/../etc/x 1",
        "/tmp/a/** 1",
        "/tmp/a 0",
        "/tmp/a -1",
        "/tmp/a nan",
        "/tmp/a inf",
        "/tmp/a",
        "/tmp/a soon",
    ],
)
def test_a_glob_that_could_reach_too_far_is_refused(line: str) -> None:
    """A glob that could reach too far is refused."""
    with pytest.raises(config.ConfigError):
        config.parse(line, "/home/owner")


@pytest.mark.skipif(os.getuid() == 0, reason="the command refuses root")
def test_the_command_sweeps_only_idle_real_directories_that_match(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command sweeps only idle real directories that match."""
    idle = make_tree(tmp_path, "cache-idle")
    other = make_tree(tmp_path, "unmatched")
    (tmp_path / "cache-link").symlink_to(other)
    (tmp_path / "cache-file").write_text("x")
    age(tmp_path / "cache-file")
    conf = tmp_path / "conf"
    conf.write_text(f"# comment\n{tmp_path}/cache-* 1\n")
    arguments = ["--config", str(conf), "--state-directory", str(tmp_path / "state")]
    assert cli.main([*arguments, "--dry-run"]) == 0, (
        "the command exited with the wrong status"
    )
    assert f"would remove: {idle} " in capsys.readouterr().out, (
        "the report does not say what happened"
    )
    assert idle.exists(), "something that had to survive is gone"
    assert cli.main(arguments) == 0, "the command exited with the wrong status"
    out = capsys.readouterr().out
    assert "removed 1 directories" in out, "the report does not say what happened"
    assert "kept 0" in out, "a link or a file must not even be a candidate"
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "cache-file",
        "cache-link",
        "conf",
        "state",
        "unmatched",
    ], "the sweep did not do what this case requires"


def test_the_command_refuses_to_run_as_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command refuses to run as root."""
    monkeypatch.setattr(os, "getuid", lambda: 0)
    assert cli.main(["--state-directory", str(tmp_path)]) == 2, (
        "the command exited with the wrong status"
    )


@pytest.mark.skipif(os.getuid() == 0, reason="the command refuses root")
def test_a_missing_configuration_fails_without_sweeping(tmp_path: Path) -> None:
    """A missing configuration fails without sweeping."""
    arguments = ["--config", str(tmp_path / "none")]
    assert cli.main([*arguments, "--state-directory", str(tmp_path)]) == 1, (
        "the command exited with the wrong status"
    )


def test_a_hash_within_a_path_is_part_of_it() -> None:
    """Only a line that begins with ``#`` is a comment."""
    text = "  # note 1\n/var/x#y/* 1\n"
    assert config.parse(text, "/home/owner") == [("/var/x#y/*", 86_400.0)], text


def test_a_comment_may_follow_an_entry() -> None:
    """A ``#`` after white space starts a comment, as handwritten lists have."""
    text = "/var/cache-* 1 # old cache\n/var/y 1\t#note\n"
    assert [p for p, _ in config.parse(text, "/home/owner")] == [
        "/var/cache-*",
        "/var/y",
    ], text


def test_the_command_releases_repositories_only_when_told(tmp_path: Path) -> None:
    """``--remove-git`` is what stands between a checkout and deletion."""
    tree = make_tree(tmp_path)
    (tree / ".git").mkdir()
    age(tree)
    conf = tmp_path / "conf"
    conf.write_text(f"{tree} 1\n")
    arguments = ["--config", str(conf), "--state-directory", str(tmp_path / "state")]
    assert cli.main(arguments) == 0, "the command failed"
    assert tree.exists(), "a checkout was removed without being asked"
    assert cli.main([*arguments, "--remove-git"]) == 0, "the command failed"
    assert not tree.exists(), "the option did not reach the sweep"
