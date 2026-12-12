"""The guard's defaults are the generic control files of a wholly public tree.

A repository with no private counterpart runs ``public_boundary.py`` with no
control-file flags. The defaults name the files under ``public-boundary/``:
a manifest that claims every path, empty private and pending lists, and a
pattern set that holds no identifier of any site. These tests run the real
files against temporary trees, so each pass has a planted fault beside it that
the same run must report.

The planted text is assembled from two halves so that this file, which is
itself scanned, never spells a generic identifier out.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
from public_boundary import classify, main, parse_lists
from public_boundary_fixtures import make_repository
from public_boundary_rules import parse_allowlist, parse_denylist

REPO_ROOT: typ.Final = Path(__file__).resolve().parents[2]
DEFAULTS: typ.Final = REPO_ROOT / "public-boundary"
CONTROLS: typ.Final = (
    "manifest.txt",
    "private-paths.txt",
    "split-pending.txt",
    "denylist.txt",
    "allow.toml",
)
# The classes a generic set may carry: the shape of a secret or of a private
# remote, never the name of a person, host or account.
GENERIC_CLASSES: typ.Final = frozenset({"vault-variable", "vault-header", "ssh-remote"})
PLANTED: typ.Final = {
    "vault-variable": "vault" + "_password_file = ~/x\n",
    "vault-header": "$" + "ANSIBLE_VAULT;1.1;AES256\n",
    "ssh-remote": "git clone git@" + "github.com:someone/repo.git\n",
}


def _tree(root: Path, extra: dict[str, str]) -> Path:
    """Build a repository holding the real default controls and *extra*."""
    files = {
        f"public-boundary/{name}": (DEFAULTS / name).read_text(encoding="utf-8")
        for name in CONTROLS
    }
    return make_repository(root, {**files, **extra}, with_control=False)


def _run(root: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    """Run the guard in block mode with no control-file flags."""
    status = main(["--repository", str(root), "--mode", "block"])
    return status, capsys.readouterr().out


def test_every_default_control_file_exists_and_parses() -> None:
    """The five files the defaults name are present and well formed."""
    for name in CONTROLS:
        assert (DEFAULTS / name).is_file(), f"public-boundary/{name} must exist"
    patterns = parse_denylist((DEFAULTS / "denylist.txt").read_text(encoding="utf-8"))
    assert {pattern.label for pattern in patterns} == GENERIC_CLASSES, (
        "the generic pattern set must hold exactly the generic classes"
    )
    entries = parse_allowlist((DEFAULTS / "allow.toml").read_text(encoding="utf-8"))
    assert all(entry.reason for entry in entries), "every exception needs a reason"


def test_a_clean_public_tree_passes_with_the_defaults(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no flags the guard classifies every path public and finds nothing."""
    root = _tree(tmp_path / "clean", {"README.md": "A public document.\n"})
    status, output = _run(root, capsys)
    assert status == 0, f"a clean tree must pass:\n{output}"
    assert " 0 findings in " in output, "the summary must report zero findings"


@pytest.mark.parametrize("label", sorted(PLANTED))
def test_a_planted_generic_identifier_is_blocked(
    label: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each generic class fails the gate in block mode and is named in the report."""
    root = _tree(tmp_path / label, {"docs/page.md": PLANTED[label]})
    status, output = _run(root, capsys)
    assert status == 1, f"a planted {label} must fail the gate:\n{output}"
    assert label in output, "the report must name the class that matched"


def test_the_manifest_claims_every_path() -> None:
    """The default manifest classifies an arbitrary path as public and nothing else."""
    lists = parse_lists(
        *(
            (DEFAULTS / name).read_text(encoding="utf-8")
            for name in ("manifest.txt", "private-paths.txt", "split-pending.txt")
        )
    )
    for path in ("a", "docs/x/y.md", ".github/workflows/z.yml", "ansible/ansible.cfg"):
        assert classify(path, lists) == ("public",), f"{path} must be public only"
