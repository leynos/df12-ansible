"""Guard the compatible dependency pair used by the shared BDD runner.

pytest-bdd 9.0.0 reads fixture storage that pytest 9.2 removed, so the runner
must hold a reviewed pair. That pair lives in one place: the locked
``tools/molecule-bdd`` project, which every root BDD consumer runs through with
``--locked``. A consumer that requested its own ``--with`` pair would resolve
beside the lock, and the two could drift apart without any recipe failing.
"""

from __future__ import annotations

import itertools
import os
import shlex
import subprocess
import tomllib
from pathlib import Path

import pytest
from coderabbit_cli_test_utils import MAKEFILE, REPO_ROOT
from molecule_makefile_test_utils import assert_makefile_contract

BDD_PROJECT = REPO_ROOT / "tools/molecule-bdd"
PYTEST_VERSION = "9.1.1"
PYTEST_BDD_VERSION = "9.0.0"
# The manifest bound that stops a relock resolving past pytest-bdd's support.
PYTEST_BOUND = "pytest>=8,<9.2"


def _dry_run(target: str) -> list[list[str]]:
    """Return every expanded command from one harmless Make dry run.

    Returns
    -------
    list[list[str]]
        Each command's argument vector, with continuations joined.
    """
    result = subprocess.run(
        ["make", "--no-print-directory", "-n", target],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    logical_lines = result.stdout.replace("\\\n", " ").splitlines()
    # Recipe comments are echoed by `make -n` like any other line, and their
    # prose need not be shell-balanced ("the gate's own floor").
    return [
        shlex.split(line)
        for line in logical_lines
        if line.strip() and not line.lstrip().startswith("#")
    ]


def _runs_the_bdd_lock(command: list[str]) -> bool:
    """Report whether a command runs through the locked BDD project.

    Returns
    -------
    bool
        True when the command passes ``--locked`` and names the BDD project.
    """
    if "--locked" not in command or "--project" not in command:
        return False
    project = command[command.index("--project") + 1]
    return Path(project) == BDD_PROJECT


@pytest.mark.parametrize("target", ["test", "typecheck", "test-bdd-compatibility"])
def test_bdd_consumers_run_through_the_locked_project(target: str) -> None:
    """Every root BDD consumer resolves the pair from the one locked project."""
    commands = _dry_run(target)
    assert any(_runs_the_bdd_lock(command) for command in commands), (
        f"{target} must run a BDD consumer through the locked BDD project"
    )
    for command in commands:
        requirements = [
            value for flag, value in itertools.pairwise(command) if flag == "--with"
        ]
        # pytest-bdd may only arrive through the lock, and a locked command
        # must not add a pytest of its own on top of the pair the lock holds.
        # Other roots, such as the scripts suite, pin a plain pytest of their
        # own and request no pytest-bdd, so they are not BDD consumers.
        assert not [r for r in requirements if r.startswith("pytest-bdd")], (
            f"{target} requests pytest-bdd beside the lock: {command!r}"
        )
        if _runs_the_bdd_lock(command):
            assert not [r for r in requirements if r.startswith("pytest")], (
                f"{target} adds a pytest requirement to the locked runner: {command!r}"
            )


def test_bdd_lock_resolves_the_reviewed_pair() -> None:
    """The lock holds the reviewed pair, and the manifest bounds a relock."""
    manifest = tomllib.loads(
        (BDD_PROJECT / "pyproject.toml").read_text(encoding="utf-8")
    )
    assert PYTEST_BOUND in manifest["project"]["dependencies"], (
        "the BDD manifest must keep pytest below the release pytest-bdd 9.0 breaks"
    )
    lock = tomllib.loads((BDD_PROJECT / "uv.lock").read_text(encoding="utf-8"))
    versions = {entry["name"]: entry["version"] for entry in lock["package"]}
    assert versions.get("pytest") == PYTEST_VERSION, (
        f"the BDD lock must resolve pytest {PYTEST_VERSION}, got {versions.get('pytest')!r}"
    )
    assert versions.get("pytest-bdd") == PYTEST_BDD_VERSION, (
        f"the BDD lock must resolve pytest-bdd {PYTEST_BDD_VERSION}, got "
        f"{versions.get('pytest-bdd')!r}"
    )


def test_bdd_requirements_have_one_source_of_intent() -> None:
    """No Makefile line declares a pytest-bdd requirement of its own."""
    source = MAKEFILE.read_text(encoding="utf-8")
    literal_requirements = [
        line
        for line in source.splitlines()
        if "--with" in line and "pytest-bdd" in line
    ]
    assert not literal_requirements, (
        "root BDD consumers must take the pair from the locked BDD project, not "
        f"declare their own: {literal_requirements!r}"
    )
    assert "PYTEST_BDD_VERSION" not in source, (
        "a run-time version override would resolve beside the lock it bypasses"
    )


def test_the_smoke_failure_stops_before_container_setup(tmp_path: Path) -> None:
    """A broken BDD environment must fail before Galaxy or scenarios can run."""
    marker = tmp_path / "expensive-setup"
    recorder = tmp_path / "unexpected-setup"
    recorder.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 0\n", encoding="utf-8")
    recorder.chmod(0o755)
    result = subprocess.run(
        [
            "make",
            "--no-print-directory",
            "molecule",
            "MOLECULE_BDD_PYTEST=false",
            f"ANSIBLE_GALAXY={recorder}",
            f"MOLECULE_SCHEDULER_PYTHON={recorder}",
        ],
        cwd=REPO_ROOT,
        env=os.environ.copy(),
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0, "a failed smoke must fail the Molecule target"
    assert not marker.exists(), (
        "BDD incompatibility must stop before collection installation or scenarios"
    )


def test_the_shared_runner_keeps_real_bash_completion_acceptance() -> None:
    """The cheap probe must supplement the three real managed-host BDD cases."""
    source = MAKEFILE.read_text(encoding="utf-8")
    assert (
        "$(MOLECULE_BDD_PYTEST) -v tests/test_bash_completion_provisioning_behaviour.py"
        in source
    ), "the actual bash-completion acceptance suite must remain in the gate"
    assert "molecule: test-bdd-compatibility molecule-dependencies" in source, (
        "the compatibility probe must precede expensive Molecule prerequisites"
    )


def test_molecule_contract_still_requires_the_collection_preflight() -> None:
    """Allowing an earlier smoke must not weaken the existing Galaxy dependency guard."""
    source = MAKEFILE.read_text(encoding="utf-8")
    without_galaxy = source.replace(
        "test-bdd-compatibility molecule-dependencies",
        "test-bdd-compatibility",
        1,
    )
    assert without_galaxy != source, "the mutation must remove the real prerequisite"
    with pytest.raises(AssertionError, match="must install collections"):
        assert_makefile_contract(without_galaxy)
