"""Behaviour tests for the admission role's package install step.

The role installs the standalone `buildlimits` distribution at one pinned
commit with `uv tool install`, and retires the `build-limits` environment and
staged source that the vendored package left behind. These tests run the real
task lists through the repository's role harness against a disposable home and
a stand-in `uv`, so the decision of when to install, and the order and scope of
the retirement, are exercised for real rather than described.
"""

from __future__ import annotations

import os
import typing as typ
from pathlib import Path

import pytest
from admission_package_install import (
    EXECUTABLES,
    active_environment,
    install_vars,
    restart_marker,
    role_defaults,
    run,
    tools_root,
    uv_calls,
)
from role_harness.runner_models import FailedRoleResult

if typ.TYPE_CHECKING:
    from role_harness import RoleHarness

OTHER_REV = "0123456789abcdef0123456789abcdef01234567"


def expected_install(revision: str, python: str = "3.14") -> str:
    """Return the `uv tool install` argument string the role must run.

    Returns
    -------
    str
        The recorded invocation, without the executable.
    """
    repository = role_defaults()["admission_package_repository"]
    return (
        f"tool install --python {python} --reinstall --force --compile-bytecode "
        f"buildlimits @ git+{repository}@{revision}"
    )


def seed_legacy_install(tmp_path: Path) -> Path:
    """Create the vendored package's tool environment, links and staged source.

    The executables point into the legacy environment, exactly as the old
    `uv tool install` left them, so a retirement that followed them would
    remove the links the new tool needs.

    Returns
    -------
    Path
        The legacy tool environment directory.
    """
    legacy = tools_root(tmp_path) / "build-limits"
    (legacy / "bin").mkdir(parents=True)
    (legacy / "uv-receipt.toml").write_text("[tool]\n", encoding="utf-8")
    bin_dir = tmp_path / "home/.local/bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    for executable in EXECUTABLES:
        script = legacy / "bin" / executable
        script.write_text("#!/bin/sh\nexit 99\n", encoding="utf-8")
        script.chmod(0o755)
        (bin_dir / executable).symlink_to(script)
    staged = tmp_path / "home/.local/src/build-limits/src/build_limits"
    staged.mkdir(parents=True)
    (staged / "alpha.py").write_text("ALPHA = 1\n", encoding="utf-8")
    return legacy


def test_a_fresh_host_installs_the_pinned_requirement(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """The role runs one `uv tool install` for the pinned commit and notifies."""
    revision = typ.cast("str", role_defaults()["admission_package_rev"])

    result = run(install_harness, install_vars(tmp_path))

    assert result.is_successful(), result
    assert uv_calls(tmp_path) == [expected_install(revision)], (
        "a fresh host needs exactly the pinned install, forced over any old links"
    )
    for executable in EXECUTABLES:
        link = tmp_path / "home/.local/bin" / executable
        assert link.resolve().is_file(), f"{executable} must resolve after install"
        assert link.resolve().parent.parent.name == "buildlimits", (
            f"{executable} must belong to the buildlimits environment"
        )
    assert (tmp_path / "home/restart-notified").exists(), (
        "an install must notify the supervisor restart"
    )


@pytest.mark.parametrize("read_failure", ["directory", "proc_mem"])
def test_a_receipt_read_error_fails_before_install_or_restart_intent(
    tmp_path: Path, install_harness: RoleHarness, read_failure: str
) -> None:
    """An unreadable receipt is an error, not evidence of an outdated install."""
    first = run(install_harness, install_vars(tmp_path))
    assert first.is_successful(), first
    restart_marker(tmp_path).unlink()
    receipt = active_environment(tmp_path) / "uv-receipt.toml"
    receipt.unlink()
    if read_failure == "directory":
        receipt.mkdir()
    else:
        # The module can open its own process memory, but a read from offset
        # zero fails with EIO even when the test runner has root privileges.
        receipt.symlink_to("/proc/self/mem")

    result = run(install_harness, install_vars(tmp_path))

    assert isinstance(result, FailedRoleResult), result
    assert len(uv_calls(tmp_path)) == 1, "a read error must not reinstall"
    assert not restart_marker(tmp_path).exists(), (
        "a read error must not record a restart for an unchanged package"
    )


def test_an_install_leaves_a_pending_restart_marker(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """The restart owed to an install is recorded where a later run can see it."""
    result = run(install_harness, install_vars(tmp_path))

    assert result.is_successful(), result
    assert restart_marker(tmp_path).exists(), (
        "an install that changed the package must record the pending restart"
    )


def test_a_converged_run_writes_no_marker(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """A rerun that finds the install current owes no restart."""
    first = run(install_harness, install_vars(tmp_path))
    assert first.is_successful(), first
    restart_marker(tmp_path).unlink()

    result = run(install_harness, install_vars(tmp_path))

    assert result.is_successful(), result
    assert not restart_marker(tmp_path).exists(), (
        "nothing changed, so no restart is owed"
    )


def test_a_second_run_changes_nothing(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """The uv receipt is the marker: a matching install is left alone."""
    variables = install_vars(tmp_path)
    first = run(install_harness, variables)
    assert first.is_successful(), first
    (tmp_path / "home/restart-notified").unlink()

    result = run(install_harness, variables)

    assert result.is_successful(), result
    assert result.changed_count == 0, result
    assert len(uv_calls(tmp_path)) == 1, "an unchanged install must not reinstall"
    assert not (tmp_path / "home/restart-notified").exists(), (
        "an unchanged install must not restart the supervisor"
    )


def test_a_new_revision_reinstalls_the_package(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """Bumping the pin installs the new commit and notifies again."""
    first = run(install_harness, install_vars(tmp_path))
    assert first.is_successful(), first

    result = run(
        install_harness, install_vars(tmp_path, admission_package_rev=OTHER_REV)
    )

    assert result.is_successful(), result
    assert uv_calls(tmp_path)[-1] == expected_install(OTHER_REV), (
        "the new pin must be the requirement that uv receives"
    )
    assert len(uv_calls(tmp_path)) == 2, "a new pin is built once"


def test_a_different_interpreter_reinstalls_the_package(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """The tool environment's interpreter is part of what is installed."""
    first = run(install_harness, install_vars(tmp_path))
    assert first.is_successful(), first
    revision = typ.cast("str", role_defaults()["admission_package_rev"])

    result = run(install_harness, install_vars(tmp_path, admission_python="3.15"))

    assert result.is_successful(), result
    assert uv_calls(tmp_path)[-1] == expected_install(revision, python="3.15"), (
        "the new interpreter must be the one uv receives"
    )


@pytest.mark.parametrize(
    "damage", ["missing", "dangling", "not_executable", "foreign_link"]
)
def test_a_damaged_executable_is_repaired_without_a_version_change(
    tmp_path: Path, install_harness: RoleHarness, damage: str
) -> None:
    """A removed, broken, unrunnable or misdirected console script is repaired.

    A link is only relinked. A damaged script means the release in use is
    damaged, so it is built again beside it, never in place.
    """
    variables = install_vars(tmp_path)
    first = run(install_harness, variables)
    assert first.is_successful(), first
    link = tmp_path / "home/.local/bin/build-limits-rustc"
    target = link.resolve()
    match damage:
        case "missing":
            link.unlink()
        case "dangling":
            target.unlink()
        case "not_executable":
            target.chmod(0o644)
        case _:
            # A link that resolves, but into some other tool's environment.
            other = tmp_path / "home/other-tool/bin/build-limits-rustc"
            other.parent.mkdir(parents=True)
            other.write_text("#!/bin/sh\n", encoding="utf-8")
            other.chmod(0o755)
            link.unlink()
            link.symlink_to(other)

    result = run(install_harness, variables)

    assert result.is_successful(), result
    assert link.is_symlink(), "the console script must be a link again"
    assert link.resolve().parent.parent.name == "buildlimits", (
        "the console script must belong to the buildlimits environment"
    )
    assert link.resolve().stat().st_mode & 0o100, "the script must be executable"
    builds = 2 if damage in {"dangling", "not_executable"} else 1
    assert len(uv_calls(tmp_path)) == builds, "only a damaged release is rebuilt"


def break_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put a `git` first on PATH that records its use and cannot run.

    Returns
    -------
    Path
        The file in which the stand-in records each invocation.
    """
    stubs = tmp_path / "git-stub"
    stubs.mkdir()
    log = stubs / "git.log"
    git = stubs / "git"
    git.write_text(f'#!/bin/sh\necho "$*" >> {log}\nexit 127\n', encoding="utf-8")
    git.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stubs}:{os.environ['PATH']}")
    return log


def test_a_missing_git_client_is_refused_with_the_remedy_before_uv_runs(
    tmp_path: Path, install_harness: RoleHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pin is fetched with git, so its absence is reported up front."""
    log = break_git(tmp_path, monkeypatch)

    result = run(install_harness, install_vars(tmp_path))

    assert isinstance(result, FailedRoleResult), result
    assert log.read_text(encoding="utf-8").strip() == "--version", (
        "the run must have failed at the git requirement: the role asked the client "
        "for its version, and uv never started"
    )
    assert uv_calls(tmp_path) == [], "uv must not start an install it cannot finish"


def test_a_current_install_does_not_need_git(
    tmp_path: Path, install_harness: RoleHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Git is required to install, not to confirm an install that is current."""
    first = run(install_harness, install_vars(tmp_path))
    assert first.is_successful(), first
    log = break_git(tmp_path, monkeypatch)

    result = run(install_harness, install_vars(tmp_path))

    assert result.is_successful(), result
    assert not log.exists(), "a current install must not even ask for git"
    assert len(uv_calls(tmp_path)) == 1, "a current install must run uv once only"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("admission_package_rev", "main"),
        ("admission_package_rev", "a3fd138"),
        ("admission_package_rev", "A3FD13801D64419C4C5C4F4558BA366CEE870013"),
        ("admission_python", "latest"),
        ("admission_package_repository", ""),
    ],
)
def test_an_unpinned_or_malformed_source_is_refused_before_uv_runs(
    tmp_path: Path, install_harness: RoleHarness, name: str, value: str
) -> None:
    """Only a full lower-case commit pins the package; uv never sees the rest."""
    result = run(install_harness, install_vars(tmp_path, **{name: value}))

    assert isinstance(result, FailedRoleResult), result
    assert uv_calls(tmp_path, "") == [], "validation must precede every uv call"


def test_the_legacy_environment_is_retired_after_the_new_install(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """The old environment goes, and the console scripts stay the new tool's."""
    legacy = seed_legacy_install(tmp_path)

    result = run(install_harness, install_vars(tmp_path))

    assert result.is_successful(), result
    assert not legacy.exists(), "the build-limits tool environment must be removed"
    assert not (tmp_path / "home/.local/src/build-limits").exists(), (
        "the staged vendored source must be removed"
    )
    for executable in EXECUTABLES:
        link = tmp_path / "home/.local/bin" / executable
        assert link.resolve().is_file(), f"{executable} must survive the retirement"
        assert link.resolve().parent.parent.name == "buildlimits", (
            f"{executable} must no longer lead into the retired environment"
        )
    assert uv_calls(tmp_path, "tool uninstall") == [], (
        "uv tool uninstall would delete the links the new tool owns"
    )


def test_retirement_is_idempotent_and_leaves_unrelated_paths(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """Once retired nothing changes, and an operator-staged tree is not touched."""
    seed_legacy_install(tmp_path)
    operator_tree = tmp_path / "home/.local/src/buildlimits"
    operator_tree.mkdir(parents=True)
    (operator_tree / "marker").write_text("keep\n", encoding="utf-8")
    variables = install_vars(tmp_path)
    first = run(install_harness, variables)
    assert first.is_successful(), first

    result = run(install_harness, variables)

    assert result.is_successful(), result
    assert result.changed_count == 0, result
    assert (operator_tree / "marker").exists(), (
        "only the role's own legacy paths may be removed"
    )


def test_a_symlinked_legacy_path_is_unlinked_not_followed(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """Removing a link to a directory must not delete what it points at."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "precious").write_text("keep\n", encoding="utf-8")
    legacy = tools_root(tmp_path) / "build-limits"
    legacy.parent.mkdir(parents=True)
    legacy.symlink_to(elsewhere)

    result = run(install_harness, install_vars(tmp_path))

    assert result.is_successful(), result
    assert not legacy.is_symlink(), "the legacy link must be removed"
    assert (elsewhere / "precious").exists(), "its target must be left alone"
