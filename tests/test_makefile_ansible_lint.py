"""Regression tests for the Makefile's lint wiring.

These tests run `make lint` against fake tool commands and hold the order and
arguments of every lint tier: Ruff, the PyPy Pylint pass, the DF12 Pylint
pass, ambrleaks, interrogate and the spelling gate, including that a failing
tier stops the later ones. They also hold the Pylint configuration the lint
target depends on: the Python baselines the Pylint passes analyse, that
`pylintrc.toml` keeps `syntax-error` enabled, and that the PyPy tier pins its
interpreter to `pypy@3.12` and runs the pinned release on managed Python.
`tests/test_pylint_tier_contract.py` runs that tier end to end.
"""

from __future__ import annotations

import json
import subprocess
import tomllib
import typing as typ
from pathlib import Path

from coderabbit_cli_test_utils import MAKEFILE, REPO_ROOT
from makefile_python_paths import PYTHON_PATHS
from makefile_report import PUBLIC_VIEW
from test_makefile_fmt import (
    MakeRun,
    _fresh_log_path,
    _make_environment,
    _prepare_uv_alias,
)

# Interrogate scans directory roots rather than the file list the other linters
# take, so a new module is covered on arrival.
INTERROGATE_ARGUMENTS = (
    "--config",
    str(REPO_ROOT / "pyproject.toml"),
    "tests",
    "scripts",
    "ansible",
)


def _fake_command_invocations(log_path: Path) -> list[tuple[str, tuple[str, ...]]]:
    """Return executable identities and arguments recorded by the fake command."""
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


def _run_lint_with_fake_commands(
    tmp_path: Path, *, ambrleaks_fails: bool = False, cwd: Path = REPO_ROOT
) -> tuple[subprocess.CompletedProcess[str], list[tuple[str, tuple[str, ...]]]]:
    """Run ``make lint`` with local command recorders instead of real linters."""
    command_path = tmp_path / "fake-lint-command.py"
    log_path = _fresh_log_path(tmp_path, "lint-command-log")
    command_path.write_text(
        """#!/usr/bin/env python3
import json
import os
import sys

with open(os.environ["MAKE_LINT_COMMAND_LOG"], "a", encoding="utf-8") as log_file:
    print(json.dumps({"executable": sys.argv[0], "arguments": sys.argv[1:]}), file=log_file)

if os.environ.get("MAKE_LINT_FAIL_AMBRLEAKS") == "1" and sys.argv[1:] == ["."]:
    raise SystemExit(23)
""",
        encoding="utf-8",
    )
    command_path.chmod(0o755)
    if cwd != REPO_ROOT:
        _prepare_uv_alias(tmp_path, str(command_path))
    environment = _make_environment(
        tmp_path,
        MakeRun(
            cwd=cwd,
            log_variable="MAKE_LINT_COMMAND_LOG",
            log_path=log_path,
            recorder=str(command_path),
        ),
    )
    environment["MAKE_LINT_FAIL_AMBRLEAKS"] = "1" if ambrleaks_fails else "0"
    command_variables = (
        "UV",
        "RUFF",
        "PYLINT",
        "DF12_PYLINT",
        "AMBRLEAKS",
        "PUBLIC_BOUNDARY",
        "INTERROGATE",
    )
    result = subprocess.run(
        [
            "make",
            "--no-print-directory",
            *PUBLIC_VIEW,
            *(f"{name}={command_path}" for name in command_variables),
            "lint",
        ],
        check=False,
        capture_output=True,
        cwd=cwd,
        env=environment,
        text=True,
    )
    invocations = _fake_command_invocations(log_path)
    assert all(executable == str(command_path) for executable, _ in invocations), (
        f"expected only {command_path} to run, got {invocations!r}"
    )
    return result, invocations


def test_make_lint_executes_with_controlled_commands(tmp_path: Path) -> None:
    """The lint target must invoke every configured linter in its defined order."""
    result, invocations = _run_lint_with_fake_commands(tmp_path)

    assert result.returncode == 0, result.stderr
    arguments = [arguments for _, arguments in invocations]
    expected_commands = (
        ("Ruff", ("check", *PYTHON_PATHS)),
        ("PyPy Pylint", ("-j", "0", "--rcfile=pylintrc.toml", *PYTHON_PATHS)),
        ("DF12 Pylint", ("-j", "0", "--rcfile=pylintrc-df12.toml", *PYTHON_PATHS)),
        ("ambrleaks", (".",)),
        ("public-boundary", ("--mode", "block")),
        ("interrogate", INTERROGATE_ARGUMENTS),
    )
    for command_name, expected_arguments in expected_commands:
        assert expected_arguments in arguments, (
            f"{command_name} must receive {expected_arguments!r}; got {arguments!r}"
        )

    ruff_index = arguments.index(expected_commands[0][1])
    pylint_index = arguments.index(expected_commands[1][1])
    df12_pylint_index = arguments.index(expected_commands[2][1])
    ambrleaks_index = arguments.index(expected_commands[3][1])
    boundary_index = arguments.index(expected_commands[4][1])
    interrogate_index = arguments.index(expected_commands[5][1])
    # The gate runs through `uv tool run --from <pinned source> typos-config-builder`,
    # so only the trailing subcommand and its arguments are stable across version bumps.
    spelling_arguments = ("typos-config-builder", "gate", "--repository", ".")
    spelling_index = next(
        index
        for index, invocation_arguments in enumerate(arguments)
        if invocation_arguments[-len(spelling_arguments) :] == spelling_arguments
    )

    assert (
        ruff_index
        < pylint_index
        < df12_pylint_index
        < ambrleaks_index
        < boundary_index
        < interrogate_index
        < spelling_index
    ), (
        "lint commands must run Ruff, PyPy Pylint, DF12 Pylint, ambrleaks, "
        "the public-boundary guard, interrogate, then spelling; "
        f"indices={(ruff_index, pylint_index, df12_pylint_index, ambrleaks_index, boundary_index, interrogate_index, spelling_index)!r}"
    )


def test_make_lint_stops_after_controlled_ambrleaks_failure(tmp_path: Path) -> None:
    """A failing ambrleaks command must stop later lint and spelling commands."""
    result, invocations = _run_lint_with_fake_commands(tmp_path, ambrleaks_fails=True)

    assert result.returncode != 0, "make lint must propagate an ambrleaks failure"
    arguments = [arguments for _, arguments in invocations]
    assert (".",) in arguments, "ambrleaks must run before its failure is propagated"
    assert INTERROGATE_ARGUMENTS not in arguments, (
        "interrogate must not run after ambrleaks fails"
    )
    spelling_arguments = ("typos-config-builder", "gate", "--repository", ".")
    assert not any(
        invocation_arguments[-len(spelling_arguments) :] == spelling_arguments
        for invocation_arguments in arguments
    ), "spelling must not run after ambrleaks fails"


def _declared_pylint_py_version() -> str:
    """Return the `py-version` the DF12 Pylint configuration declares."""
    config = tomllib.loads((REPO_ROOT / "pylintrc-df12.toml").read_text())
    return typ.cast("str", config["tool"]["pylint"]["main"]["py-version"])


def _declared_ruff_target_version() -> str:
    """Return the `target-version` Ruff declares in the root configuration."""
    config = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())
    return typ.cast("str", config["tool"]["ruff"]["target-version"])


def test_df12_pylint_analyses_the_source_baseline() -> None:
    """DF12 Pylint must analyse the 3.12 source baseline, not a newer one."""
    assert _declared_pylint_py_version() == "3.12", (
        "pylintrc-df12.toml must set py-version = '3.12' so Pylint assumes the "
        "semantics of the Rocky Linux 10 system interpreter the tree must run "
        f"on; got {_declared_pylint_py_version()!r}"
    )


def test_pylint_and_ruff_agree_on_the_source_baseline() -> None:
    """Pylint's py-version and Ruff's target-version must name one baseline."""
    pylint_version = _declared_pylint_py_version()
    ruff_version = _declared_ruff_target_version()
    normalised_ruff = ruff_version.removeprefix("py")
    expected = f"{normalised_ruff[0]}.{normalised_ruff[1:]}"

    assert pylint_version == expected, (
        "the DF12 Pylint py-version and the Ruff target-version must describe "
        "the same source baseline, or one linter will accept syntax the other "
        f"rejects; pylintrc-df12.toml={pylint_version!r}, "
        f"pyproject.toml={ruff_version!r}"
    )


def test_pypy_pylint_reports_unparseable_modules() -> None:
    """The PyPy Pylint tier must fail on a module its interpreter cannot parse.

    Disabling `syntax-error` let every module the managed PyPy could not parse
    pass with no messages at all, so those modules were never linted.
    """
    config = tomllib.loads((REPO_ROOT / "pylintrc.toml").read_text())
    disabled = config["tool"]["pylint"]["messages control"]["disable"]

    assert "syntax-error" not in disabled, (
        "pylintrc.toml must not disable syntax-error: a module PyPy cannot "
        f"parse would then be skipped silently; disable={disabled!r}"
    )


def test_pypy_pylint_pins_the_interpreter_minor_version() -> None:
    """The PyPy Pylint tier must name the PyPy minor version it parses with.

    A bare `pypy` follows whatever uv resolves next, which changed the parsed
    grammar underneath the gate with no commit in this repository.
    """
    declarations = [
        line.split("?=", 1)[1].strip()
        for line in MAKEFILE.read_text().splitlines()
        if line.startswith("PYLINT_PYTHON ?=")
    ]

    assert declarations == ["pypy@3.12"], (
        "the Makefile must declare PYLINT_PYTHON ?= pypy@3.12 exactly once; "
        f"got {declarations!r}"
    )


def test_pypy_pylint_runs_the_pinned_release_on_managed_python() -> None:
    """The PyPy Pylint tier must run the pinned release on managed PyPy.

    Without `--managed-python`, a system PyPy 3.12 could stand in for the
    uv-managed interpreter the developers' guide documents.
    """
    definitions = [
        line.split("=", 1)[1].strip()
        for line in MAKEFILE.read_text().splitlines()
        if line.startswith("PYLINT =")
    ]

    assert len(definitions) == 1, f"expected one PYLINT definition; got {definitions!r}"
    for fragment in (
        "tool run --managed-python --python $(PYLINT_PYTHON)",
        "--from 'pylint==$(PYLINT_VERSION)' pylint",
    ):
        assert fragment in definitions[0], (
            f"PYLINT must contain {fragment!r}: {definitions[0]}"
        )
