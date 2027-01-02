"""The first move off uv's tool directory keeps the old commit for a rollback.

An upgrade that changes the pin and the layout together would otherwise retire
the only install of the old commit, and going back would need a build.
"""

from __future__ import annotations

import os
import subprocess
import typing as typ

from admission_package_install import (
    active_environment,
    install_vars,
    releases_root,
    run,
    tools_root,
    uv_calls,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

    from role_harness import RoleHarness

OLD_REV = "0123456789abcdef0123456789abcdef01234567"


def seed_uv_tool(tmp_path: Path, revision: str) -> Path:
    """Install *revision* the way the earlier role did and return its directory.

    Returns
    -------
    Path
        The environment in uv's tool directory.
    """
    variables = install_vars(tmp_path)
    bin_dir = str(variables["admission_bin_dir"])
    subprocess.run(
        [
            str(variables["admission_uv"]),
            "tool",
            "install",
            "--python",
            "3.14",
            "--force",
            f"buildlimits @ git+{variables['admission_package_repository']}@{revision}",
        ],
        check=True,
        env={
            **os.environ,
            "UV_TOOL_BIN_DIR": bin_dir,
            "UV_TOOL_DIR": str(tools_root(tmp_path)),
        },
    )
    return tools_root(tmp_path) / "buildlimits"


def receipt_names(environment: Path, revision: str) -> bool:
    """Report whether the environment's receipt names *revision*.

    Returns
    -------
    bool
        True when it does.
    """
    text = (environment / "uv-receipt.toml").read_text(encoding="utf-8")
    return f"?rev={revision}" in text


def previous_environment(tmp_path: Path) -> Path:
    """Return the tool environment of the release recorded as previous.

    Returns
    -------
    Path
        The environment reached through the `previous` link.
    """
    return releases_root(tmp_path) / "previous/tools/buildlimits"


def fail_builds_of(tmp_path: Path, revision: str) -> Path:
    """Make the `uv` stand-in refuse to build *revision*.

    Returns
    -------
    Path
        The switch file; removing it restores the builder.
    """
    switch = tmp_path / "home/.local/bin/fail-rev"
    switch.write_text(revision, encoding="utf-8")
    return switch


def test_a_rollback_after_the_first_upgrade_needs_no_builder(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """The old commit is built beside the new one and recorded as previous."""
    legacy = seed_uv_tool(tmp_path, OLD_REV)
    pinned = install_vars(tmp_path)
    pin = str(pinned["admission_package_rev"])

    upgraded = run(install_harness, pinned)

    assert upgraded.is_successful(), upgraded
    assert receipt_names(active_environment(tmp_path), pin), "the pin is active"
    assert receipt_names(previous_environment(tmp_path), OLD_REV), "the old is kept"
    assert not legacy.exists(), "the old commit is held by a release now"

    (tmp_path / "home/.local/bin/fail-install").touch()
    builds = len(uv_calls(tmp_path))
    rolled_back = run(install_harness, {**pinned, "admission_package_rev": OLD_REV})

    assert rolled_back.is_successful(), rolled_back
    assert receipt_names(active_environment(tmp_path), OLD_REV), "rolled back"
    assert len(uv_calls(tmp_path)) == builds, "no build and so no network"


def test_a_legacy_commit_that_cannot_be_built_leaves_the_old_install(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """The upgrade goes on; the old environment stays and is never retired."""
    legacy = seed_uv_tool(tmp_path, OLD_REV)
    fail_builds_of(tmp_path, OLD_REV)
    pinned = install_vars(tmp_path)
    pin = str(pinned["admission_package_rev"])

    first = run(install_harness, pinned)
    second = run(install_harness, pinned)

    assert first.is_successful(), first
    assert second.is_successful(), second
    assert receipt_names(active_environment(tmp_path), pin), "upgraded"
    assert receipt_names(legacy, OLD_REV), "the old environment is untouched"
    assert not previous_environment(tmp_path).exists(), "nothing is claimed"


def test_an_unreadable_legacy_commit_leaves_the_old_install(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """A receipt that names no commit cannot be rebuilt, so nothing is removed."""
    legacy = seed_uv_tool(tmp_path, OLD_REV)
    (legacy / "uv-receipt.toml").write_text("[tool]\n", encoding="utf-8")

    result = run(install_harness, install_vars(tmp_path))

    assert result.is_successful(), result
    assert legacy.is_dir(), "the old environment stays"


def test_a_run_stopped_between_the_two_builds_finishes_on_the_next(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """The kept build is reused, and the links stay on the old install until then."""
    legacy = seed_uv_tool(tmp_path, OLD_REV)
    pinned = install_vars(tmp_path)
    pin = str(pinned["admission_package_rev"])
    switch = fail_builds_of(tmp_path, pin)
    adapter = tmp_path / "home/.local/bin/build-limits-rustc"

    stopped = run(install_harness, pinned)

    assert not stopped.is_successful(), "the new build fails"
    assert adapter.resolve().is_relative_to(legacy), "the links have not moved"
    switch.unlink()
    builds = len(uv_calls(tmp_path))
    finished = run(install_harness, pinned)

    assert finished.is_successful(), finished
    assert len(uv_calls(tmp_path)) == builds + 1, "only the new build is repeated"
    assert receipt_names(previous_environment(tmp_path), OLD_REV), "the old is kept"
