"""Verify real Git fixtures are portable and isolated from operator settings."""

import shlex
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    GitModule,
    git,
    upstream,
)


def _configure_hostile_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, configuration: str
) -> Path:
    """Install a private failing hook and opt-in operator signing policy."""
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    marker = tmp_path / "hook-ran"
    hook = hooks / "pre-commit"
    hook.write_text(f"#!/bin/sh\nprintf ran > {shlex.quote(str(marker))}\nexit 1\n")
    hook.chmod(0o755)
    if configuration == "global":
        config = tmp_path / "operator.gitconfig"
        config.write_text(
            f"[commit]\n\tgpgsign = true\n[core]\n\thooksPath = {hooks}\n"
        )
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    else:
        monkeypatch.setenv("GIT_CONFIG_COUNT", "2")
        monkeypatch.setenv("GIT_CONFIG_KEY_0", "commit.gpgsign")
        monkeypatch.setenv("GIT_CONFIG_VALUE_0", "true")
        monkeypatch.setenv("GIT_CONFIG_KEY_1", "core.hooksPath")
        monkeypatch.setenv("GIT_CONFIG_VALUE_1", str(hooks))
    return marker


@pytest.mark.parametrize("configuration", ["global", "overrides"])
def test_fixture_git_ignores_operator_hooks_and_signing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, configuration: str
) -> None:
    """Operator signing and hooks must not run during local fixture commits."""
    marker = _configure_hostile_git(tmp_path, monkeypatch, configuration)
    source = tmp_path / "source"
    assert upstream(source) == source.as_uri(), (
        "Fixture initialization and commits must ignore operator Git settings."
    )
    assert not marker.exists(), "Fixture commits must never execute operator hooks."
    module = GitModule()
    binary = module.get_bin_path("git", required=True)
    status, _, _ = module.run_command([
        binary,
        "-C",
        str(source),
        "commit",
        "--allow-empty",
        "-m",
        "isolated",
    ])
    assert status == 0, (
        "Module fixture commands must ignore operator Git configuration."
    )
    assert not marker.exists(), (
        "Module fixture commands must not execute operator hooks."
    )


def test_fixture_git_resolves_the_clean_path_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Git installation outside /usr/bin must be selected from PATH."""
    binary = GitModule.get_bin_path("git", required=True)
    assert binary, "The test requires an available real Git installation."
    directory = tmp_path / "bin"
    directory.mkdir()
    portable = directory / "git"
    portable.symlink_to(binary)
    monkeypatch.setenv("PATH", str(directory))
    resolved = GitModule.get_bin_path("git", required=True)
    assert resolved == str(portable), (
        "Fixture resolution must use the PATH installation."
    )
    source = tmp_path / "source"
    upstream(source)
    assert git(source, "rev-parse", "--is-inside-work-tree") == "true", (
        "Fixture Git must operate with the selected portable binary."
    )


@pytest.mark.parametrize(
    ("setting", "expected"),
    [("gc.auto", "0"), ("maintenance.auto", "false")],
)
def test_fixture_git_disables_automatic_maintenance(
    tmp_path: Path, setting: str, expected: str
) -> None:
    """Both fixture Git boundaries disable background repository maintenance.

    Parameters
    ----------
    tmp_path : Path
        Isolated repository and Git fixture state.
    setting : str
        Git configuration key queried through both real command paths.
    expected : str
        Disabled value required for deterministic snapshots.
    """
    source = tmp_path / "source"
    upstream(source)
    assert git(source, "config", "--get", setting) == expected, (
        "Fixture setup must disable automatic Git maintenance."
    )
    module = GitModule()
    status, output, _ = module.run_command([
        module.get_bin_path("git", required=True),
        "-C",
        str(source),
        "config",
        "--get",
        setting,
    ])
    assert status == 0 and output.strip() == expected, (
        "Fixture module commands must disable automatic Git maintenance."
    )


def test_fixture_module_preserves_explicit_environment_updates(tmp_path: Path) -> None:
    """Call-specific command settings override the isolated fixture environment."""
    source = tmp_path / "source"
    upstream(source)
    module = GitModule()
    status, output, _ = module.run_command(
        [
            module.get_bin_path("git", required=True),
            "-C",
            str(source),
            "config",
            "--get",
            "fixture.explicit",
        ],
        environ_update={
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "fixture.explicit",
            "GIT_CONFIG_VALUE_0": "preserved",
        },
    )
    assert status == 0 and output.strip() == "preserved", (
        "Explicit environ_update values must reach the actual Git subprocess."
    )


def test_fixture_git_excludes_lody_routing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fixture resolution and remote commands must bypass Lody Git routing."""
    binary = GitModule.get_bin_path("git", required=True)
    assert binary, "The test requires an available real Git installation."
    home = tmp_path / "home"
    routed = home / ".lody/bin"
    routed.mkdir(parents=True)
    marker = tmp_path / "lody-ran"
    shim = routed / "git"
    shim.write_text(f"#!/bin/sh\nprintf ran > {shlex.quote(str(marker))}\nexit 99\n")
    shim.chmod(0o755)
    portable = tmp_path / "bin"
    portable.mkdir()
    (portable / "git").symlink_to(binary)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{routed}:{portable}")
    monkeypatch.setenv("GIT_EXEC_PATH", str(routed))
    module = GitModule()
    resolved = module.get_bin_path("git", required=True)
    assert resolved == str(portable / "git"), "Lody PATH entries must not resolve Git."
    source = tmp_path / "source"
    url = upstream(source)
    status, output, _ = module.run_command([resolved, "ls-remote", url, "HEAD"])
    assert status == 0 and output.strip(), "Remote fixture commands must use real Git."
    assert not marker.exists(), "Neither fixture helper may execute the Lody shim."


def test_fixture_git_has_no_fixed_binary_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing PATH installation must fail rather than choose /usr/bin/git."""
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(RuntimeError, match="Missing executable git"):
        GitModule.get_bin_path("git", required=True)
