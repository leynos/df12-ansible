"""Verify the diagnostics install without probing live host services.

The Lody commands are copied from the role; sysdoctor is installed by uv, which
the tests replace with a stand-in that reproduces its receipt and links.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import typing as typ

from conftest import REPO_ROOT
from lody_diagnostics_fake_uv import FORMER_MODULES, plant_fake_uv
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    from pathlib import Path


COMMANDS = ("lody-session-tree", "lody-session-report")
SYSDOCTOR_COMMANDS = ("sysdoctor", "sysdoctor-buildlimits", "sysdoctor-cargo-cache")
ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/lody_diagnostics"
FILES = ROLE / "files"


def _private_modules() -> tuple[str, ...]:
    """Return every private module the role ships beside its launchers.

    Returns
    -------
    tuple[str, ...]
        Module file names, so a helper added to the role cannot be left
        uninstalled without failing this contract. The sysdoctor modules are
        the installed tool's, not the role's.
    """
    return tuple(
        sorted(path.name for path in FILES.glob("*.py") if "sysdoctor" not in path.name)
    )


def _run_installed_help(launcher: str, home: Path) -> subprocess.CompletedProcess[str]:
    """Run one installed launcher's help from an unrelated directory.

    Parameters
    ----------
    launcher : str
        Installed command name under the private home's ``.local/bin``.
    home : Path
        Private home the role converged against.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The completed help invocation, which must not need the source tree.
    """
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in {"PYTHONPATH", "PYTHONHOME"}
    }
    return subprocess.run(
        [sys.executable, str(home / ".local/bin" / launcher), "--help"],
        cwd=home.parent,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def _variables(home: Path) -> dict[str, object]:
    """Return the host facts the role reads, for a private home."""
    return {"ansible_env": {"HOME": str(home), "PATH": os.environ["PATH"]}}


def _host(tmp_path: Path) -> tuple[Path, Path, RoleHarness]:
    """Return a private home, its bin directory and a harness, with a fake uv."""
    home = tmp_path / "home"
    bin_dir = home / ".local/bin"
    plant_fake_uv(bin_dir)
    # The role reads df12.packaging's receipt module, so the harness searches the
    # repository's own collections rather than its fixture collection.
    config = RoleHarnessConfig(
        collections_path=REPO_ROOT / "ansible/ansible_collections"
    )
    return home, bin_dir, RoleHarness(tmp_path / "runner", str(ROLE), config=config)


def test_diagnostic_installation_preserves_files_and_converges(tmp_path: Path) -> None:
    """Install executable snapshots once while retaining unrelated user commands."""
    home, bin_dir, harness = _host(tmp_path)
    unrelated = bin_dir / "existing-command"
    unrelated.write_bytes(b"user-owned command\n")
    variables = _variables(home)

    result = harness.converge(variables)
    assert result.is_successful(), result
    for command in COMMANDS:
        installed = bin_dir / command
        assert installed.read_bytes() == (FILES / command).read_bytes(), (
            f"{command} must preserve the bundled snapshot"
        )
        assert stat.S_IMODE(installed.stat().st_mode) == 0o755, (
            f"{command} must be executable by the owner"
        )
    assert unrelated.read_bytes() == b"user-owned command\n", (
        "installation must preserve unrelated user commands"
    )
    for name in _private_modules():
        module = bin_dir / name
        assert module.read_bytes() == (FILES / name).read_bytes(), (
            f"The private {name} module must be installed beside its launcher"
        )
        assert stat.S_IMODE(module.stat().st_mode) == 0o644, (
            "Imported modules must not be installed as executable commands"
        )

    second = harness.converge(variables)
    assert second.is_successful(), second
    assert second.changed_count == 0, (
        "unchanged snapshots must converge without changes"
    )
    calls = (home / ".fake-uv-calls").read_text(encoding="utf-8").splitlines()
    assert len(calls) == 1, "the second run must not install again"


def test_sysdoctor_commands_are_links_into_the_uv_tool(tmp_path: Path) -> None:
    """The three commands lead into the tool environment, not to copied files."""
    home, bin_dir, harness = _host(tmp_path)
    assert harness.converge(_variables(home)).is_successful(), "convergence"

    for command in SYSDOCTOR_COMMANDS:
        link = bin_dir / command
        assert link.is_symlink(), f"{command} must be a uv link"
        assert link.resolve() == (
            home / ".local/share/uv/tools/sysdoctor/bin" / command
        ), f"{command} must lead into the sysdoctor tool"
    calls = (home / ".fake-uv-calls").read_text(encoding="utf-8")
    assert "sysdoctor @ git+https://github.com/leynos/sysdoctor@" in calls, (
        "the requirement must name the repository and the pinned commit"
    )


def _plant_copied_install(bin_dir: Path) -> None:
    """Leave what the role used to copy: launchers and the sysdoctor modules."""
    for command in SYSDOCTOR_COMMANDS:
        (bin_dir / command).write_text("#!/bin/sh\necho copied\n", encoding="utf-8")
    for module in FORMER_MODULES:
        (bin_dir / module).write_text("# copied\n", encoding="utf-8")


def test_a_host_with_the_copied_files_is_upgraded(tmp_path: Path) -> None:
    """The first run replaces the copied launchers and retires the modules."""
    home, bin_dir, harness = _host(tmp_path)
    _plant_copied_install(bin_dir)

    assert harness.converge(_variables(home)).is_successful(), "convergence"

    for command in SYSDOCTOR_COMMANDS:
        assert (bin_dir / command).is_symlink(), f"{command} is still a copy"
    leftovers = sorted(name for name in FORMER_MODULES if (bin_dir / name).exists())
    assert not leftovers, f"copied modules remain: {leftovers}"
    assert (bin_dir / "lody_session_tree_cli.py").exists(), (
        "the Lody modules are not sysdoctor's and must stay"
    )


def test_a_failed_install_keeps_the_copied_commands(tmp_path: Path) -> None:
    """When uv fails, the old launchers and modules are still in place."""
    home, bin_dir, harness = _host(tmp_path)
    _plant_copied_install(bin_dir)
    (home / ".fake-uv-fail").write_text("", encoding="utf-8")

    result = harness.converge(_variables(home))

    assert not result.is_successful(), "a failed install must fail the run"
    for command in SYSDOCTOR_COMMANDS:
        assert not (bin_dir / command).is_symlink(), f"{command} was replaced"
        assert "copied" in (bin_dir / command).read_text(encoding="utf-8"), (
            f"{command} was rewritten"
        )
    assert all((bin_dir / name).exists() for name in FORMER_MODULES), (
        "the modules must outlive a failed install"
    )


def test_an_invalid_revision_is_rejected_before_any_change(tmp_path: Path) -> None:
    """A branch name fails the pin check; uv never runs and nothing is copied."""
    home, bin_dir, harness = _host(tmp_path)
    _plant_copied_install(bin_dir)
    variables = {**_variables(home), "lody_diagnostics_sysdoctor_rev": "main"}

    result = harness.converge(variables)

    assert not result.is_successful(), "a branch is not a pin"
    assert not (home / ".fake-uv-calls").exists(), "uv must not run"
    assert not (bin_dir / "lody-session-tree").exists(), "no task may change the host"
    assert all((bin_dir / name).exists() for name in FORMER_MODULES), "old files stay"


def test_lody_launchers_report_help_from_an_unrelated_directory(
    tmp_path: Path,
) -> None:
    """An installed layout must import its helpers without the source tree."""
    home, _bin_dir, harness = _host(tmp_path)
    assert harness.converge(_variables(home)).is_successful(), (
        "convergence must succeed"
    )

    for launcher in COMMANDS:
        completed = _run_installed_help(launcher, home)
        assert completed.returncode == 0, (launcher, completed.stderr)
        assert "usage:" in completed.stdout, (launcher, completed.stdout)
