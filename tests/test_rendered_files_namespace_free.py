"""Keep collection names out of files that roles write to managed hosts.

A template or bundled file is copied to a host verbatim, so a collection name
in one of its comments becomes host state: moving the role to another
namespace then rewrites the file and fires its handlers, although nothing the
host uses has changed. The ``df12`` rename did exactly that to the guildmaster
options file, whose handler restarts the token pool.
"""

from __future__ import annotations

import re
import subprocess
import typing as typ
from pathlib import Path

import pytest

REPO_ROOT: typ.Final = Path(__file__).resolve().parents[1]
DEPLOYED_DIRECTORIES: typ.Final = frozenset({"templates", "files"})
COLLECTION_NAME: typ.Final = re.compile(r"(?<![\w.-])df12\.[a-z_]+\b")


def is_deployed_role_file(path: str) -> bool:
    """Return whether ``path`` is a role template or bundled file.

    Molecule scenario fixtures are excluded: they run on test containers and
    legitimately address roles by fully qualified name.
    """
    parts = path.split("/")
    if "roles" not in parts or "molecule" in parts:
        return False
    return bool(DEPLOYED_DIRECTORIES.intersection(parts[parts.index("roles") :]))


def collection_names_in(text: str) -> list[str]:
    """Return each fully qualified collection name that ``text`` mentions."""
    return COLLECTION_NAME.findall(text)


def deployed_role_files() -> list[str]:
    """Return every tracked role template and bundled file under ``ansible/``."""
    listing = subprocess.run(
        ["git", "ls-files", "-z", "--", "ansible"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [
        path for path in listing.split("\0") if path and is_deployed_role_file(path)
    ]


def test_no_deployed_role_file_names_a_collection() -> None:
    """No template or bundled role file embeds a ``df12`` collection name."""
    paths = deployed_role_files()
    assert paths, "expected to find role templates and bundled files"
    offenders = {
        path: names
        for path in paths
        if (
            names := collection_names_in(
                (REPO_ROOT / path).read_text(encoding="utf-8", errors="replace")
            )
        )
    }
    assert not offenders, f"deployed role files name a collection: {offenders}"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("# df12.buildlimits.handover owns this file.", ["df12.buildlimits"]),
        ("# the buildlimits handover role owns this file.", []),
        ("see https://pdf12.example/df12 for details", []),
    ],
)
def test_collection_names_are_detected(text: str, expected: list[str]) -> None:
    """The detector finds a planted name and ignores look-alikes."""
    found = collection_names_in(text)
    assert found == expected, f"expected {expected} in {text!r}, found {found}"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (
            "ansible/ansible_collections/df12/workstation/roles/git/templates/gitconfig.j2",
            True,
        ),
        ("ansible/ansible_collections/df12/buildlimits/roles/handover/files/x", True),
        (
            "ansible/ansible_collections/df12/workstation/roles/git/molecule/rocky10/files/fake.py",
            False,
        ),
        (
            "ansible/ansible_collections/df12/workstation/roles/git/tasks/main.yml",
            False,
        ),
        (
            "ansible/ansible_collections/df12/packaging/plugins/modules/uv_tool.py",
            False,
        ),
    ],
)
def test_deployed_role_files_are_recognized(path: str, *, expected: bool) -> None:
    """Templates and bundled files count; scenarios and tasks do not."""
    assert is_deployed_role_file(path) is expected, f"misclassified {path}"
