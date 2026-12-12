"""Unit tests for the Dafny Molecule ``fake-dotnet.py`` command-shape guards.

The Molecule scenarios rely on ``fake-dotnet.py`` dispatching only a complete
``dotnet tool install/update --global dafny --version <version>`` invocation and
rejecting everything else. These tests drive the script's public ``main`` entry
point so the dispatch and command-shape guards are exercised directly, including
incomplete and unsupported ``argv`` cases.
"""

from __future__ import annotations

import importlib.util
import json
import stat
import sys
import typing as typ
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FAKE_DOTNET_PATH = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/dafny/molecule/rocky10/files/fake-dotnet.py"
)

INSTALL_ARGV = ["tool", "install", "--global", "dafny", "--version", "4.11.0"]
UPDATE_ARGV = ["tool", "update", "--global", "dafny", "--version", "4.11.0"]


class FakeDotnet(typ.Protocol):
    """Structural type for the fake dotnet module's public entry point."""

    def main(self) -> int:
        """Return the process exit status for the current ``sys.argv``."""


def _load_fake_dotnet() -> FakeDotnet:
    """Import ``fake-dotnet.py`` as a module from its file path."""
    spec = importlib.util.spec_from_file_location("fake_dotnet", FAKE_DOTNET_PATH)
    if spec is None or spec.loader is None:
        msg = f"Could not load fake dotnet module from {FAKE_DOTNET_PATH}"
        raise ImportError(msg)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return typ.cast("FakeDotnet", module)


@pytest.fixture(scope="module")
def fake_dotnet() -> FakeDotnet:
    """Return the fake dotnet module, imported once per test module."""
    return _load_fake_dotnet()


def _sandbox_paths(tmp_path: Path) -> tuple[Path, Path]:
    """Return the (fake HOME, command-log) sandbox paths under *tmp_path*."""
    return tmp_path / "home", tmp_path / "log" / "commands.jsonl"


def _invoke_main(
    module: FakeDotnet,
    argv: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> int:
    """Run ``main`` with *argv* under a controlled HOME and command-log path."""
    home, log_path = _sandbox_paths(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("DAFNY_FAKE_DOTNET_LOG", str(log_path))
    monkeypatch.setattr(sys, "argv", ["dotnet", *argv])
    return module.main()


def _logged_argv(log_path: Path) -> list[list[str]]:
    """Return the argv lists recorded in the fake dotnet command log."""
    if not log_path.exists():
        return []
    return [
        json.loads(line)["argv"]
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line
    ]


@pytest.mark.parametrize(
    "case",
    [(INSTALL_ARGV, "install"), (UPDATE_ARGV, "update")],
)
def test_main_dispatches_complete_command(
    fake_dotnet: FakeDotnet,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[list[str], str],
) -> None:
    """A complete install/update command is logged and writes a version shim."""
    argv, operation = case
    home, log_path = _sandbox_paths(tmp_path)

    rc = _invoke_main(fake_dotnet, argv, tmp_path, monkeypatch)

    assert rc == 0, f"a complete {operation} command must dispatch successfully"
    assert _logged_argv(log_path) == [argv], (
        f"the {operation} command must be logged exactly once"
    )
    shim = home / ".dotnet" / "tools" / "dafny"
    assert shim.is_file(), f"the {operation} must write a dafny shim"
    assert "dafny 4.11.0" in shim.read_text(encoding="utf-8"), (
        "the shim must report the pinned version"
    )
    assert shim.stat().st_mode & stat.S_IXUSR, "the shim must be executable"


@pytest.mark.parametrize(
    "case",
    [
        (["tool", "install", "--global", "dafny", "--version"], "missing version"),
        (["tool", "install", "--global", "dafny", "--version", ""], "empty version"),
        (
            ["tool", "install", "--global", "dafny", "--version", "4.11.0", "extra"],
            "extra argument",
        ),
        (
            ["tool", "update", "--global", "dafny", "--version"],
            "update missing version",
        ),
        (
            ["tool", "install", "--global", "other", "--version", "4.11.0"],
            "wrong package",
        ),
        (["tool", "list", "--global"], "unsupported subcommand"),
        ([], "no arguments"),
    ],
)
def test_main_rejects_malformed_invocations(
    fake_dotnet: FakeDotnet,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[list[str], str],
) -> None:
    """Incomplete or unsupported commands exit 2 and mutate no state."""
    argv, reason = case
    home, log_path = _sandbox_paths(tmp_path)

    rc = _invoke_main(fake_dotnet, argv, tmp_path, monkeypatch)

    assert rc == 2, f"{reason} must be rejected with exit code 2"
    assert _logged_argv(log_path) == [], f"{reason} must not be logged"
    assert not (home / ".dotnet" / "tools" / "dafny").exists(), (
        f"{reason} must not write a shim"
    )
