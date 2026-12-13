"""Regression tests for the formatter Makefile target graph.

``make fmt`` aggregates ``fmt-python`` and ``fmt-markdown``, so dropping,
reordering, or widening one of those targets silently changes what a
contributor runs before a commit.  These tests execute the real Makefile with
every formatter command replaced by a recorder, then assert the recorded
invocations.  The Markdown recipes are the estate baseline that concordat's
``markdown-formatting-baseline`` rule audits: ``mdtablefix`` over the
Git-selected Markdown set, then ``markdownlint-cli2 --fix``.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import typing as typ
from pathlib import Path

from coderabbit_cli_test_utils import MAKEFILE, REPO_ROOT
from makefile_python_paths import PYTHON_PATHS, REQUIRED_PYTHON_PATHS
from makefile_report import PUBLIC_VIEW

RUFF_RECORDER = "fake-ruff-formatter.py"
MDTABLEFIX_RECORDER = "fake-mdtablefix.py"
MDLINT_RECORDER = "fake-markdownlint-cli2.py"
MDTABLEFIX_SELECT = ("--git", "--include-untracked")
MDTABLEFIX_RULES = ("--wrap", "--renumber", "--breaks", "--ellipsis", "--fences")
RECORDER = """#!/usr/bin/env python3
import json
import os
import sys

with open(os.environ["MAKE_FMT_COMMAND_LOG"], "a", encoding="utf-8") as log_file:
    print(
        json.dumps({"executable": sys.argv[0], "arguments": sys.argv[1:]}),
        file=log_file,
    )
"""


class Recorders(typ.NamedTuple):
    """The recorder executables standing in for each formatter."""

    ruff: str
    mdtablefix: str
    mdlint: str


class MakeRun(typ.NamedTuple):
    """The working directory and recorder details for one Makefile run."""

    cwd: Path
    log_variable: str
    log_path: Path
    recorder: str


def _write_recorders(tmp_path: Path) -> Recorders:
    """Create the executable recorders that stand in for each formatter."""
    paths = Recorders(
        ruff=str(tmp_path / RUFF_RECORDER),
        mdtablefix=str(tmp_path / MDTABLEFIX_RECORDER),
        mdlint=str(tmp_path / MDLINT_RECORDER),
    )
    for recorder in paths:
        path = Path(recorder)
        path.write_text(RECORDER, encoding="utf-8")
        path.chmod(0o755)
    return paths


def _executables(invocations: list[tuple[str, tuple[str, ...]]]) -> list[str]:
    """Return the executable recorded for each invocation, in order."""
    return [executable for executable, _ in invocations]


def _recorded_invocations(log_path: Path) -> list[tuple[str, tuple[str, ...]]]:
    """Return the executable and arguments recorded for each invocation."""
    return [
        (
            typ.cast("str", record["executable"]),
            tuple(typ.cast("list[str]", record["arguments"])),
        )
        for record in (
            typ.cast("dict[str, object]", json.loads(line))
            for line in log_path.read_text(encoding="utf-8").splitlines()
        )
    ]


def _fresh_log_path(tmp_path: Path, name: str) -> Path:
    """Return an unused recorder log path so repeated runs never append."""
    candidate = tmp_path / f"{name}.jsonl"
    index = 1
    while candidate.exists():
        candidate = tmp_path / f"{name}-{index}.jsonl"
        index += 1
    return candidate


def _prepare_uv_alias(tmp_path: Path, recorder: str) -> None:
    """Create the ``uv`` alias a relocated Makefile run resolves."""
    uv_alias = tmp_path / "uv"
    uv_alias.unlink(missing_ok=True)
    uv_alias.symlink_to(recorder)


def _make_environment(tmp_path: Path, run: MakeRun) -> dict[str, str]:
    """Return a Make environment for a checkout or relocated run."""
    environment: dict[str, str] = dict(os.environ)
    environment[run.log_variable] = str(run.log_path)
    if run.cwd == REPO_ROOT:
        return environment
    # A nested make would otherwise inherit this invocation's flags, and a
    # Molecule override would apply a caller's run identity to another tree.
    for name in ("MAKEFLAGS", "MAKELEVEL"):
        environment.pop(name, None)
    for name in tuple(environment):
        if name.startswith("MOLECULE_"):
            environment.pop(name, None)
    environment["PATH"] = f"{tmp_path}:{environment.get('PATH', '')}"
    return environment


def _run_target(
    tmp_path: Path, target: str, *, cwd: Path = REPO_ROOT
) -> tuple[Recorders, list[tuple[str, tuple[str, ...]]]]:
    """Run one Makefile target with every formatter command replaced."""
    recorders = _write_recorders(tmp_path)
    log_path = _fresh_log_path(tmp_path, f"{target}-command-log")
    if cwd != REPO_ROOT:
        _prepare_uv_alias(tmp_path, recorders.ruff)
    result = subprocess.run(
        [
            "make",
            "--no-print-directory",
            *PUBLIC_VIEW,
            f"RUFF={recorders.ruff}",
            f"MDTABLEFIX={recorders.mdtablefix}",
            f"MDLINT={recorders.mdlint}",
            target,
        ],
        check=False,
        capture_output=True,
        cwd=cwd,
        env=_make_environment(
            tmp_path,
            MakeRun(
                cwd=cwd,
                log_variable="MAKE_FMT_COMMAND_LOG",
                log_path=log_path,
                recorder=recorders.ruff,
            ),
        ),
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return recorders, _recorded_invocations(log_path)


def test_fmt_python_formats_then_fixes_import_order(tmp_path: Path) -> None:
    """Python formatting must run the formatter, then the import sorter."""
    recorders, invocations = _run_target(tmp_path, "fmt-python")
    assert _executables(invocations) == [recorders.ruff, recorders.ruff], (
        "fmt-python must run the pinned Ruff formatter twice"
    )
    commands = [arguments for _, arguments in invocations]
    assert commands[0] == ("format", *PYTHON_PATHS), (
        "the formatter must receive every Python path"
    )
    assert commands[1] == ("check", "--select", "I", "--fix", *PYTHON_PATHS), (
        "the import sorter must fix every Python path"
    )


def test_the_python_scope_keeps_its_required_paths() -> None:
    """The expanded scope still holds every path that must stay formatted."""
    missing = [path for path in REQUIRED_PYTHON_PATHS if path not in PYTHON_PATHS]
    assert not missing, f"PYTHON_PATHS dropped required paths: {missing}"


def test_ruff_formatter_and_import_sorter_share_the_pinned_release() -> None:
    """Both Ruff passes must resolve through the single pinned version."""
    makefile_text = MAKEFILE.read_text(encoding="utf-8")
    assert re.search(r"(?m)^RUFF_VERSION \?= \d+\.\d+\.\d+$", makefile_text), (
        "the Ruff release must stay pinned in one variable"
    )
    assert "tool run --from ruff==$(RUFF_VERSION) ruff" in makefile_text, (
        "Ruff invocations must resolve through RUFF_VERSION"
    )


def test_fmt_markdown_rewrites_then_lints_the_git_selected_markdown(
    tmp_path: Path,
) -> None:
    """Markdown formatting must run mdtablefix in place, then the linter's fixer."""
    recorders, invocations = _run_target(tmp_path, "fmt-markdown")
    assert _executables(invocations) == [recorders.mdtablefix, recorders.mdlint], (
        "fmt-markdown must run mdtablefix, then markdownlint-cli2"
    )
    commands = [arguments for _, arguments in invocations]
    assert commands[0] == ("--in-place", *MDTABLEFIX_SELECT, *MDTABLEFIX_RULES), (
        "mdtablefix must rewrite the Git-selected Markdown with the estate rules"
    )
    assert commands[1] == ("--fix", "**/*.md"), (
        "markdownlint-cli2 must fix every Markdown file the configuration selects"
    )


def test_fmt_aggregates_python_then_markdown(tmp_path: Path) -> None:
    """``make fmt`` must run the Python formatter before the Markdown ones."""
    recorders, invocations = _run_target(tmp_path, "fmt")
    assert _executables(invocations) == [
        recorders.ruff,
        recorders.ruff,
        recorders.mdtablefix,
        recorders.mdlint,
    ], "fmt must aggregate both scoped formatters in order"
    arguments = [arguments for _, arguments in invocations]
    assert arguments[0] == ("format", *PYTHON_PATHS), (
        "fmt must keep the Python formatter scope"
    )
    assert arguments[1] == ("check", "--select", "I", "--fix", *PYTHON_PATHS), (
        "fmt must keep the import sorter scope"
    )
    assert arguments[2] == ("--in-place", *MDTABLEFIX_SELECT, *MDTABLEFIX_RULES), (
        "fmt must keep the Markdown formatter scope"
    )


def test_check_fmt_verifies_formatting_read_only(tmp_path: Path) -> None:
    """The check target must report drift without rewriting any source."""
    recorders, invocations = _run_target(tmp_path, "check-fmt")
    assert _executables(invocations) == [
        recorders.ruff,
        recorders.ruff,
        recorders.mdtablefix,
    ], "check-fmt must verify the Ruff gates and the Markdown gate"
    commands = [arguments for _, arguments in invocations]
    assert commands[0] == ("format", "--check", *PYTHON_PATHS), (
        "check-fmt must check formatting without rewriting files"
    )
    assert commands[1] == ("check", "--select", "I", "--diff", *PYTHON_PATHS), (
        "check-fmt must report import-order drift without rewriting files"
    )
    assert commands[2] == ("--check", *MDTABLEFIX_SELECT, *MDTABLEFIX_RULES), (
        "check-fmt must check the same Markdown selection mdtablefix rewrites"
    )
