"""Exercise UV resolution for the container-free BDD compatibility preflight."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from coderabbit_cli_test_utils import REPO_ROOT

# `command -v` reports a path even when it is not executable under POSIX
# shells such as dash, while bash rejects it. The preflight must behave the
# same on both, so the regression runs the recipe under a strict POSIX shell
# rather than trusting whatever /bin/sh the host happens to provide.
STRICT_POSIX_SHELL = shutil.which("dash")


def _write_uv(path: Path) -> None:
    """Write an executable UV stand-in that records its argument vector."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$@" > "$BDD_UV_COMMAND_LOG"\n',
        encoding="utf-8",
    )
    path.chmod(0o755)


def _make_environment(tmp_path: Path) -> dict[str, str]:
    """Supply Make's discovery tools while deliberately omitting UV from PATH.

    Returns
    -------
    dict[str, str]
        A subprocess environment with an isolated home and command directory.
    """
    command_directory = tmp_path / "commands"
    command_directory.mkdir()
    for command in ("git", "id", "tr", "cut", "nproc", "getconf", "basename"):
        executable = shutil.which(command)
        assert executable is not None, f"{command} is required for Makefile discovery"
        (command_directory / command).symlink_to(executable)
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in {"UV", "MAKEFLAGS", "MAKEOVERRIDES"}
    }
    environment.update({
        "HOME": str(tmp_path / "home"),
        "PATH": str(command_directory),
        "BDD_UV_COMMAND_LOG": str(tmp_path / "uv-arguments"),
    })
    return environment


def _run_smoke(
    environment: dict[str, str], *overrides: str, shell: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the actual smoke target with controlled executable discovery.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The Make exit status and captured output.
    """
    arguments = ["/usr/bin/make", "--no-print-directory", "test-bdd-compatibility"]
    arguments.extend(overrides)
    if shell is not None:
        arguments.append(f"SHELL={shell}")
    return subprocess.run(
        arguments,
        cwd=REPO_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.parametrize("selection", ["fallback", "explicit"])
def test_smoke_accepts_the_selected_uv_outside_path(
    tmp_path: Path, selection: str
) -> None:
    """The preflight must accept both fallback and explicitly selected executables."""
    environment = _make_environment(tmp_path)
    selected = Path(environment["HOME"]) / ".local/bin/uv"
    _write_uv(selected)
    overrides = (f"UV={selected}",) if selection == "explicit" else ()

    result = _run_smoke(environment, *overrides)

    assert result.returncode == 0, result.stdout + result.stderr
    arguments = (
        Path(environment["BDD_UV_COMMAND_LOG"]).read_text(encoding="utf-8").splitlines()
    )
    assert arguments[:4] == [
        "run",
        "--locked",
        "--project",
        str(REPO_ROOT / "tools/molecule-bdd"),
    ], "the resolved executable must run the locked BDD project"
    assert arguments[-3:] == [
        "pytest",
        "-v",
        "tests/fixtures/bdd_compatibility/steps.py",
    ], "the selected executable must receive the actual smoke scenario"


def test_smoke_ignores_retired_version_overrides(tmp_path: Path) -> None:
    """The pair comes from the lock, so a run-time version request reaches nothing.

    The runner once took ``PYTEST_VERSION`` and ``PYTEST_BDD_VERSION`` and
    forwarded them as ``--with`` requirements. Against a locked project that
    would resolve beside the lock, so trying a pair now means editing the BDD
    manifest and relocking. A caller still passing the old variables must not
    be able to smuggle a requirement past ``--locked``.
    """
    environment = _make_environment(tmp_path)
    selected = Path(environment["HOME"]) / ".local/bin/uv"
    _write_uv(selected)

    result = _run_smoke(environment, "PYTEST_VERSION=8.4.2", "PYTEST_BDD_VERSION=8.1.0")

    assert result.returncode == 0, result.stdout + result.stderr
    arguments = (
        Path(environment["BDD_UV_COMMAND_LOG"]).read_text(encoding="utf-8").splitlines()
    )
    assert "--with" not in arguments, (
        f"the locked smoke runner must not receive a requirement of its own: {arguments!r}"
    )
    assert "--locked" in arguments, "the smoke runner must read the lock"


def _preflight_shells() -> list[str | None]:
    """Return the shells the preflight must agree on, skipping absent ones.

    Returns
    -------
    list[str | None]
        Absolute shell paths, plus ``None`` for the host default.
    """
    shells: list[str | None] = [None]
    if STRICT_POSIX_SHELL is not None:
        shells.append(STRICT_POSIX_SHELL)
    return shells


@pytest.mark.parametrize("selected_state", ["missing", "not-executable"])
@pytest.mark.parametrize(
    "shell",
    _preflight_shells(),
    ids=lambda shell: "default-shell" if shell is None else "strict-posix",
)
def test_smoke_validates_selected_uv_instead_of_another_path_copy(
    tmp_path: Path, selected_state: str, shell: str | None
) -> None:
    """A PATH copy must not make an invalid explicit UV selection acceptable."""
    environment = _make_environment(tmp_path)
    _write_uv(Path(environment["PATH"]) / "uv")
    selected = tmp_path / "selected-uv"
    if selected_state == "not-executable":
        selected.write_text("not an executable\n", encoding="utf-8")
        selected.chmod(0o644)

    result = _run_smoke(environment, f"UV={selected}", shell=shell)

    assert result.returncode != 0, "an unusable selected executable must fail preflight"
    assert (
        f"resolved uv executable '{selected}' was not found or is not executable"
        in result.stderr
    ), "preflight must diagnose the selected UV rather than an unrelated PATH command"
    assert not Path(environment["BDD_UV_COMMAND_LOG"]).exists(), (
        "no UV command may run when the selected executable is invalid"
    )
