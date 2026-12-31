"""Run the real Makefile recipes against disposable copies of the tree.

The completeness contract must prove how the gates behave when a fixture is
unlisted or omitted from one recipe without touching the checkout. This module
copies the Makefile and the CodeGraph daemon scenario into a temporary root,
runs the four real targets there with recording commands, and mutates only the
copied Makefile.

Public API
----------
record_targets(tmp_path, root)
    Run the four real recipes against *root* with recording commands.
build_disposable_tree(tmp_path, source_root=REPO_ROOT)
    Copy the Makefile and scenario into a recorder-friendly tree.
assert_baseline_passes(tmp_path, tree, exclusions)
    Prove a pristine disposable tree reports no missing fixture path.
enrol_fixture(makefile, relative)
    Add one fixture path to the Makefile's explicit daemon list.
omit_from_one_gate(makefile, case, control_path)
    Filter the control path from exactly one recipe line's expansion.

Private helpers
---------------
_recorder_dir(tmp_path, name)
    Return a fresh recorder directory for one target run.
_init_git_repository(root)
    Initialize a throwaway repository for the Makefile's branch probe.
_copy_coderabbit_matches(root)
    Copy the files the installer wildcard resolves so both trees agree.
"""

from __future__ import annotations

import dataclasses as dc
import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed Git argv.
import typing as typ
from pathlib import Path

from codegraph_fixture_gate_contract import (
    FIXTURE_LIST_VARIABLE,
    SCENARIO,
    Recordings,
    discover_fixture_modules,
)
from codegraph_fixture_gate_exclusions import (
    Exclusion,
    evaluate_gates,
    render_reports,
)
from coderabbit_cli_test_utils import REPO_ROOT
from makefile_python_paths import PYTHON_PATHS
from test_makefile_ansible_lint import _run_lint_with_fake_commands
from test_makefile_fmt import _run_target
from test_makefile_typecheck import _run_typecheck

CODERABBIT_CLI: typ.Final = (
    "ansible/ansible_collections/agentic/agent_configs/plugins/modules/"
    "coderabbit_cli.py"
)
CODERABBIT_MODULE_UTILS: typ.Final = (
    "ansible/ansible_collections/agentic/agent_configs/plugins/module_utils"
)


@dc.dataclass(frozen=True, slots=True)
class OmissionCase:
    """One recipe line whose only subject expansion a control filters."""

    gate: str
    marker: str
    variable: str


@dc.dataclass(frozen=True, slots=True)
class DisposableTree:
    """A copied Makefile and scenario that recorders can run against."""

    root: Path
    inventory: tuple[str, ...]


OMISSION_CASES: typ.Final = (
    OmissionCase(
        "fmt-python-format",
        "$(RUFF) format $(PYTHON_PATHS)",
        "$(PYTHON_PATHS)",
    ),
    OmissionCase(
        "fmt-python-imports",
        "$(RUFF) check --select I --fix $(PYTHON_PATHS)",
        "$(PYTHON_PATHS)",
    ),
    OmissionCase(
        "check-fmt-format",
        "$(RUFF) format --check $(PYTHON_PATHS)",
        "$(PYTHON_PATHS)",
    ),
    OmissionCase(
        "check-fmt-imports",
        "$(RUFF) check --select I --diff $(PYTHON_PATHS)",
        "$(PYTHON_PATHS)",
    ),
    OmissionCase(
        "ruff-lint",
        "$(RUFF) check $(PYTHON_PATHS)",
        "$(PYTHON_PATHS)",
    ),
    OmissionCase(
        "pylint-standard",
        "$(PYLINT) -j 0 --rcfile=pylintrc.toml $(PYLINT_TARGETS)",
        "$(PYLINT_TARGETS)",
    ),
    OmissionCase(
        "pylint-df12",
        "$(DF12_PYLINT) -j 0 --rcfile=pylintrc-df12.toml $(PYLINT_TARGETS)",
        "$(PYLINT_TARGETS)",
    ),
    OmissionCase(
        "typecheck-collection",
        "$(MOLECULE_BDD_RUN) --with ty==$(TY_VERSION) ty check",
        "$(CODEGRAPH_DAEMON_FIXTURES_PY)",
    ),
)


def _recorder_dir(tmp_path: Path, name: str) -> Path:
    """Return a fresh recorder directory for one target run."""
    path = tmp_path / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def record_targets(tmp_path: Path, root: Path) -> Recordings:
    """Run the four real recipes against ``root`` with recording commands.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Directory that holds one recorder subdirectory per target.
    root : pathlib.Path
        Tree whose Makefile and scenario the recipes must read.

    Returns
    -------
    Recordings
        Recorded invocations keyed by the Makefile target that produced them.
    """
    recordings: Recordings = {}
    for target in ("fmt-python", "check-fmt"):
        _, recordings[target] = _run_target(
            _recorder_dir(tmp_path, target), target, cwd=root
        )
    result, lint_invocations = _run_lint_with_fake_commands(
        _recorder_dir(tmp_path, "lint"), cwd=root
    )
    assert result.returncode == 0, result.stderr
    recordings["lint"] = lint_invocations
    recordings["typecheck"] = _run_typecheck(
        _recorder_dir(tmp_path, "typecheck"), cwd=root
    )
    return recordings


def _init_git_repository(root: Path) -> None:
    """Initialize a throwaway repository for the Makefile's branch probe."""
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("GIT_")
    }
    environment.update({"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
    subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed Git argv.
        ["/usr/bin/git", "init", "--quiet", "--initial-branch=main", str(root)],
        cwd=root,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )


def _copy_coderabbit_matches(root: Path) -> None:
    """Copy the files the installer wildcard resolves so both trees agree."""
    for path in PYTHON_PATHS:
        is_installer = path == CODERABBIT_CLI or (
            path.startswith(f"{CODERABBIT_MODULE_UTILS}/")
            and Path(path).name.startswith("coderabbit_install")
        )
        if is_installer:
            destination = root / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO_ROOT / path, destination)


def build_disposable_tree(
    tmp_path: Path, *, source_root: Path = REPO_ROOT
) -> DisposableTree:
    """Copy the Makefile and scenario into a recorder-friendly tree.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Parent directory for the copied tree.
    source_root : pathlib.Path, default=REPO_ROOT
        Tree whose Makefile and scenario are copied.

    Returns
    -------
    DisposableTree
        The copied root and the fixture inventory discovered inside it.
    """
    root = tmp_path / "tree"
    assert " " not in str(root), f"a recipe path cannot contain whitespace: {root}"
    root.mkdir(parents=True)
    shutil.copy2(source_root / "Makefile", root / "Makefile")
    shutil.copytree(source_root / SCENARIO, root / SCENARIO, symlinks=True)
    _copy_coderabbit_matches(root)
    _init_git_repository(root)
    return DisposableTree(root, discover_fixture_modules(root))


def assert_baseline_passes(
    tmp_path: Path, tree: DisposableTree, exclusions: dict[str, Exclusion]
) -> None:
    """Prove a pristine disposable tree reports no missing fixture path.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Directory that holds the recorder subdirectories.
    tree : DisposableTree
        The pristine tree to record and evaluate.
    exclusions : dict[str, Exclusion]
        The reviewed register the checkout contract applies.
    """
    reports = evaluate_gates(
        tree.inventory, record_targets(tmp_path, tree.root), exclusions
    )
    assert not any(report.missing for report in reports), render_reports(reports)


def enrol_fixture(makefile: Path, relative: str) -> None:
    """Add one fixture path to the Makefile's explicit daemon list.

    Parameters
    ----------
    makefile : pathlib.Path
        Copied Makefile to edit.
    relative : str
        Repository-relative path to add.
    """
    text = makefile.read_text(encoding="utf-8")
    anchor = f"{FIXTURE_LIST_VARIABLE} = \\\n"
    assert text.count(anchor) == 1, (
        f"expected exactly one {FIXTURE_LIST_VARIABLE} definition"
    )
    updated = text.replace(anchor, f"{anchor}\t{relative} \\\n", 1)
    assert updated != text, "enrolment must change the Makefile"
    assert updated.count(relative) == 1, "enrolment must add the path exactly once"
    makefile.write_text(updated, encoding="utf-8")


def omit_from_one_gate(makefile: Path, case: OmissionCase, control_path: str) -> None:
    """Filter the control path from exactly one recipe line's expansion.

    Parameters
    ----------
    makefile : pathlib.Path
        Copied Makefile to edit.
    case : OmissionCase
        The recipe line and subject expansion the control mutates.
    control_path : str
        Repository-relative fixture path the selected gate still receives.
    """
    lines = makefile.read_text(encoding="utf-8").splitlines(keepends=True)
    matches = [index for index, line in enumerate(lines) if case.marker in line]
    assert len(matches) == 1, (
        f"{case.marker!r} must identify one {case.gate} recipe line; "
        f"matched {len(matches)}"
    )
    index = matches[0]
    line = lines[index]
    assert line.count(case.variable) == 1, (
        f"{case.variable} must expand once on the {case.gate} line"
    )
    replacement = f"$(filter-out {control_path},{case.variable})"
    lines[index] = line.replace(case.variable, replacement, 1)
    assert lines[index] != line, f"the {case.gate} mutation must change the recipe"
    makefile.write_text("".join(lines), encoding="utf-8")
