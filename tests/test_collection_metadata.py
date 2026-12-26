"""Hold every collection's published metadata and licence to ADR 0025.

ExecPlan ``EP-M2`` puts the collections in the ``df12`` namespace under the ISC
licence, with one repository URL and one named author. These tests read the
real ``galaxy.yml`` and ``LICENSE`` files, so a new collection, or a drifted
field, fails here instead of reaching the public repository.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
import yaml

REPO_ROOT: typ.Final = Path(__file__).resolve().parents[1]
COLLECTIONS_ROOT: typ.Final = REPO_ROOT / "ansible/ansible_collections"
PUBLIC_REPOSITORY: typ.Final = "https://github.com/leynos/df12-ansible"
EXPECTED_COLLECTIONS: typ.Final = (
    "agent_configs",
    "buildlimits",
    "packaging",
    "scaleway",
    "workstation",
)
LICENCE_TITLE: typ.Final = "ISC License"
COPYRIGHT_PREFIX: typ.Final = "Copyright (c) 2026 "


def _copyright_holder() -> str:
    """Return the holder named on the repository LICENSE's copyright line.

    The holder is read rather than spelled out, so this public-bound test
    carries no identity of its own: ``LICENSE`` and ``galaxy.yml`` are the only
    files the boundary guard lets name the author.
    """
    lines = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8").splitlines()
    (line,) = (ln for ln in lines if ln.startswith(COPYRIGHT_PREFIX))
    return line.removeprefix(COPYRIGHT_PREFIX)


def _collection_roots() -> list[Path]:
    """Return every collection directory under ``ansible_collections``."""
    return sorted(
        path.parent
        for path in COLLECTIONS_ROOT.glob("*/*/galaxy.yml")
        if path.is_file()
    )


def _galaxy(root: Path) -> dict[str, typ.Any]:
    """Load one collection's ``galaxy.yml``."""
    return yaml.safe_load((root / "galaxy.yml").read_text(encoding="utf-8"))


def test_the_collections_are_exactly_the_df12_set() -> None:
    """No collection lives outside the namespace, and none is missing."""
    found = [(root.parent.name, root.name) for root in _collection_roots()]

    assert found == [("df12", name) for name in EXPECTED_COLLECTIONS], (
        f"expected the df12 collections {EXPECTED_COLLECTIONS}, found {found}"
    )


@pytest.mark.parametrize("root", _collection_roots(), ids=lambda root: root.name)
def test_galaxy_metadata_names_the_public_repository(root: Path) -> None:
    """Each ``galaxy.yml`` carries the ISC licence, the author and the URLs."""
    metadata = _galaxy(root)

    assert metadata["namespace"] == "df12", f"{root.name}: namespace"
    assert metadata["name"] == root.name, f"{root.name}: name must match its directory"
    assert metadata["license"] == ["ISC"], f"{root.name}: licence"
    assert metadata["authors"] == [_copyright_holder()], f"{root.name}: authors"
    assert metadata["repository"] == PUBLIC_REPOSITORY, f"{root.name}: repository"
    assert metadata["homepage"] == PUBLIC_REPOSITORY, f"{root.name}: homepage"
    assert metadata["issues"] == f"{PUBLIC_REPOSITORY}/issues", f"{root.name}: issues"


@pytest.mark.parametrize("root", _collection_roots(), ids=lambda root: root.name)
def test_every_collection_ships_its_documentation_files(root: Path) -> None:
    """A collection needs a README, a licence and a runtime floor."""
    for name in ("README.md", "LICENSE", "meta/runtime.yml"):
        assert (root / name).is_file(), f"{root.name} lacks {name}"
    runtime = yaml.safe_load((root / "meta/runtime.yml").read_text(encoding="utf-8"))
    assert str(runtime["requires_ansible"]).startswith(">="), (
        f"{root.name}: requires_ansible must state a minimum version"
    )


@pytest.mark.parametrize(
    "licence",
    [REPO_ROOT / "LICENSE", *(root / "LICENSE" for root in _collection_roots())],
    ids=lambda path: str(path.relative_to(REPO_ROOT)),
)
def test_licence_files_are_isc_and_identical(licence: Path) -> None:
    """The repository and every collection carry one ISC text."""
    text = licence.read_text(encoding="utf-8")

    assert text.splitlines()[0] == LICENCE_TITLE, f"{licence}: not an ISC licence"
    assert f"{COPYRIGHT_PREFIX}{_copyright_holder()}" in text, (
        f"{licence}: copyright line"
    )
    assert text == (REPO_ROOT / "LICENSE").read_text(encoding="utf-8"), (
        f"{licence} must match the repository LICENSE"
    )


def _claims_mit(path: Path) -> bool:
    """Report whether a text file declares the MIT licence."""
    if path.suffix not in {".py", ".yml", ".md"}:
        return False
    text = path.read_text(encoding="utf-8", errors="ignore")
    return "MIT License" in text or "license: MIT" in text


def test_no_collection_file_still_claims_the_mit_licence() -> None:
    """File headers and role metadata follow the collection's licence."""
    offenders = [
        str(path.relative_to(REPO_ROOT))
        for root in _collection_roots()
        for path in root.rglob("*")
        if path.is_file() and _claims_mit(path)
    ]

    assert offenders == [], f"files still claiming MIT: {offenders[:5]}"
