"""Behavioural tests for the guard's command line, exit codes and output.

Each test builds a throwaway Git repository, because the guard reads the
tracked file list from ``git ls-files -z`` and the tests must exercise that
path rather than a stand-in for it.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
from public_boundary import main
from public_boundary_fixtures import ALPHA, BETA, control_arguments, make_repository

CLEAN: typ.Final = {"pub/clean.txt": "nothing to see\n", "priv/inv.txt": "x\n"}
LEAKY: typ.Final = {
    **CLEAN,
    "pub/leak.txt": f"line one\n{ALPHA}\n",
    "priv/private-note.txt": f"{BETA} is fine here\n",
}


def _run(
    root: Path,
    mode: str,
    capsys: pytest.CaptureFixture[str],
    *extra: str,
) -> tuple[int, str, str]:
    """Run the guard on *root* and return its status and captured streams."""
    status = main([*control_arguments(root), "--mode", mode, *extra])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


def test_report_mode_passes_despite_findings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Report mode exists so the gate can land before the baseline is clean."""
    root = make_repository(tmp_path / "repo", LEAKY)

    status, out, _ = _run(root, "report", capsys)

    assert status == 0, "report mode must not fail on findings"
    assert "pub/leak.txt:2: alpha" in out, "the finding must be named by path and line"


def test_block_mode_fails_on_a_finding(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Block mode is the gate the later milestones switch on."""
    root = make_repository(tmp_path / "repo", LEAKY)

    status, out, _ = _run(root, "block", capsys)

    assert status == 1, "block mode must fail when a public-bound file leaks"
    assert "pub/leak.txt:2: alpha" in out, "the failure must name the finding"


def test_block_mode_passes_on_a_clean_tree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A private file may name private things without failing the gate."""
    root = make_repository(tmp_path / "repo", {**CLEAN, "priv/n.txt": f"{ALPHA}\n"})

    status, out, _ = _run(root, "block", capsys)

    assert status == 0, f"private content must never fail the gate; output: {out}"
    assert "priv/n.txt" not in out, "an out-of-scope file must not be reported"


def test_default_mode_is_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Omitting ``--mode`` must not block, so a bare invocation is harmless."""
    root = make_repository(tmp_path / "repo", LEAKY)

    status = main(control_arguments(root))
    capsys.readouterr()

    assert status == 0, "the default mode must be report"


@pytest.mark.parametrize("mode", ["report", "block"])
def test_an_unclassified_path_fails_in_every_mode(
    mode: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The totality invariant holds even while findings are only reported."""
    root = make_repository(tmp_path / "repo", {**CLEAN, "stray/new.txt": "x\n"})

    status, out, err = _run(root, mode, capsys)

    assert status == 1, "an unclassified tracked path must fail the gate"
    assert "stray/new.txt" in out + err, "the stray path must be named"
    assert "unclassified" in out + err, "the failure must say why"


@pytest.mark.parametrize("mode", ["report", "block"])
def test_a_doubly_classified_path_fails_in_every_mode(
    mode: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two lists claiming one path would let either answer win silently."""
    root = make_repository(tmp_path / "repo", CLEAN)
    manifest = root / "site/public-manifest.txt"
    manifest.write_text(manifest.read_text() + "priv/inv.txt\n", encoding="utf-8")

    status, out, err = _run(root, mode, capsys)

    assert status == 1, "a path matching two lists must fail the gate"
    assert "priv/inv.txt" in out + err, "the ambiguous path must be named"
    assert "ambiguous" in out + err, "the failure must say why"


def test_matched_text_is_hidden_unless_asked_for(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Output is logged by CI, so it must not echo the private text itself."""
    root = make_repository(tmp_path / "repo", LEAKY)

    _, hidden, _ = _run(root, "report", capsys)
    _, shown, _ = _run(root, "report", capsys, "--show-matches")

    assert ALPHA not in hidden, "the default output must not reveal the match"
    assert f"pub/leak.txt:2: alpha: {ALPHA}" in shown, "--show-matches must reveal it"


def test_summary_counts_findings_by_class_and_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The summary is the baseline later milestones drive to zero."""
    files = {
        **CLEAN,
        "pub/a.txt": f"{ALPHA}\n{ALPHA}\n{BETA}\n",
        "pub/sub/b.txt": f"{ALPHA}\n",
        "root-public.txt": f"{BETA}\n",
    }
    root = make_repository(tmp_path / "repo", files)

    _, out, _ = _run(root, "report", capsys)

    counted = {line.strip() for line in out.splitlines() if line.startswith("  ")}
    assert counted == {"alpha: 3", "beta: 2", "pub: 4", "(root): 1"}, (
        "three alpha and two beta lines are planted, four under pub/ and one at the root"
    )


def test_binary_files_are_classified_but_not_scanned(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Undecodable content is skipped without hiding the file from totality."""
    files = {**CLEAN, "pub/blob.bin": b"\xff\xfe\x00" + ALPHA.encode()}
    root = make_repository(tmp_path / "repo", files)

    status, out, _ = _run(root, "block", capsys)

    assert status == 0, f"binary content must not be scanned; output: {out}"
    stray = make_repository(tmp_path / "stray", {**files, "elsewhere.bin": b"\xff"})
    status, _, _ = _run(stray, "report", capsys)
    assert status == 1, "a binary file must still be subject to totality"


def test_an_allowlist_entry_silences_exactly_its_class(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The allowlist file named on the command line is honoured."""
    root = make_repository(
        tmp_path / "repo", {**CLEAN, "pub/a.txt": f"{ALPHA}\n{BETA}\n"}
    )
    allow = root / "site/public-boundary-allow.toml"
    allow.write_text(
        '[[allow]]\npath = "pub/a.txt"\nclass = "alpha"\nreason = "synthetic"\n',
        encoding="utf-8",
    )

    _, out, _ = _run(root, "report", capsys)

    assert "pub/a.txt:1: alpha" not in out, "the allowed class must be silent"
    assert "pub/a.txt:2: beta" in out, "another class on the path must still report"


@pytest.mark.parametrize(
    "broken",
    [
        ("site/public-boundary-allow.toml", '[[allow]]\npath = "x"\nclass = "alpha"\n'),
        ("site/private-denylist.txt", "# class: bad\n(unclosed\n"),
        ("site/public-manifest.txt", "!negated\n"),
    ],
)
def test_a_malformed_control_file_is_a_usage_error(
    broken: tuple[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A control file that cannot be read must not be mistaken for a pass."""
    root = make_repository(tmp_path / "repo", CLEAN)
    name, content = broken
    (root / name).write_text(content, encoding="utf-8")

    status, _, err = _run(root, "report", capsys)

    assert status == 2, "a malformed control file is a usage error, not a verdict"
    assert name.rsplit("/", maxsplit=1)[-1] in err, "stderr must name the file"


def test_a_missing_control_file_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A path typo must not silently disable the gate."""
    root = make_repository(tmp_path / "repo", CLEAN)
    (root / "site/private-denylist.txt").unlink()

    status, _, err = _run(root, "block", capsys)

    assert status == 2, "an unreadable deny-list must not pass the gate"
    assert "private-denylist.txt" in err, "stderr must name the missing file"
