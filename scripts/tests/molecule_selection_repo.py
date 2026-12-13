"""Build a small repository that has the same shape as the real one.

The graph reads a ``Makefile``, role directories, a collection and scenario
files. Each helper here writes one of those, so a test states only what it
varies and the fixture stays readable.
"""

from __future__ import annotations

import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - git builds the repository.
import textwrap
import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

GATE_RECIPE = (
    "molecule-scenario-{name}:\n"
    "\tcd {role_dir} && $(MOLECULE) test -s {scenario}\n\n"
    "molecule-cleanup-{name}:\n"
    "\tcd {role_dir} && $(MOLECULE) destroy -s {scenario}\n\n"
)


def write(root: Path, relative: str, text: str = "") -> None:
    """Create *relative* below *root* with dedented *text*."""
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text), encoding="utf-8")


def makefile(
    root: Path, scenarios: dict[str, tuple[str, str]], extra: str = ""
) -> None:
    """Write a Makefile whose scenario targets map *name* to (role_dir, scenario)."""
    targets = " \\\n".join(f"\tmolecule-scenario-{name}" for name in scenarios)
    recipes = "".join(
        GATE_RECIPE.format(name=name, role_dir=role_dir, scenario=scenario)
        for name, (role_dir, scenario) in scenarios.items()
    )
    write(
        root,
        "Makefile",
        f"MOLECULE_SCENARIO_TARGETS = \\\n{targets}\n\ntest-podman:\n\t@true\n\n"
        f"{recipes}{extra}",
    )


def role(
    root: Path, role_dir: str, tasks: str = "- ansible.builtin.debug: {}\n"
) -> None:
    """Write a role with a task file and one scenario named ``rocky10``."""
    write(root, f"{role_dir}/tasks/main.yml", tasks)
    write(root, f"{role_dir}/molecule/rocky10/molecule.yml", "driver: {name: podman}\n")
    write(root, f"{role_dir}/molecule/rocky10/converge.yml", "- hosts: all\n")


def git_repository(root: Path) -> None:
    """Initialise *root* as a git repository on ``main`` with one commit."""
    for args in (
        ["init", "-q", "-b", "main"],
        ["config", "user.email", "t@example.invalid"],
        ["config", "user.name", "t"],
        ["add", "-A"],
        ["commit", "-q", "-m", "base"],
    ):
        commit(root, args)


def commit(root: Path, args: list[str]) -> str:
    """Run git with *args* in *root* and return its output.

    Returns
    -------
    str
    """
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv.
        [shutil.which("git") or "git", "-C", str(root), *args],
        capture_output=True,
        check=True,
        text=True,
    )
    return result.stdout


def branch(root: Path, name: str, edits: dict[str, str]) -> str:
    """Commit *edits* on a new branch from ``main`` and return its head sha.

    Returns
    -------
    str
    """
    commit(root, ["checkout", "-q", "-b", name, "main"])
    for relative, text in edits.items():
        write(root, relative, text)
    commit(root, ["add", "-A"])
    commit(root, ["commit", "-q", "-m", name])
    return commit(root, ["rev-parse", "HEAD"]).strip()
