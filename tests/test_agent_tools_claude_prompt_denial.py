"""Run the role tasks that stop Claude Code waiting on a permission prompt."""

from __future__ import annotations

import json
import typing as typ

import pytest
import yaml
from ansible_collections.df12.agent_configs.plugins.modules import json_file
from ansible_module_runner import run_module
from codex_config_support import harness_for, variables
from conftest import REPO_ROOT
from role_harness import FailedRoleResult

if typ.TYPE_CHECKING:
    from pathlib import Path

    from role_harness import RoleHarness

_TASKS: typ.Final = "claude_prompt_denial"
_EXISTING: typ.Final = {
    "model": "example-model",
    "env": {"KEPT": "1"},
    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "true"}]}]},
    "permissions": {
        "allow": ["Bash(ls:*)"],
        "ask": ["Bash(git push:*)"],
        "deny": ["Read(./secrets/**)"],
        "defaultMode": "acceptEdits",
    },
}


def _claude(home: Path, version: str) -> None:
    """Install a ``claude`` that only reports *version*."""
    executable = home / ".bun/bin/claude"
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_text(
        f"#!/bin/sh\nprintf '%s\\n' '{version} (Claude Code)'\n", encoding="utf-8"
    )
    executable.chmod(0o755)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """Return a home with a supported Claude Code and no settings yet.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.

    Returns
    -------
    Path
        The home directory the role is pointed at.
    """
    path = tmp_path / "owner"
    (path / ".claude").mkdir(parents=True)
    _claude(path, "2.1.319")
    return path


def _harness(tmp_path: Path) -> RoleHarness:
    """Return a harness for the role's permission-prompt tasks."""
    return harness_for(tmp_path, "agent_tools", _TASKS)


def _enabled(home: Path, **overrides: object) -> dict[str, object]:
    """Return the variables of a run that asks for the setting."""
    return variables(
        home, agent_tools_claude_deny_instead_of_prompting=True, **overrides
    )


def test_the_setting_is_created_where_no_settings_exist(
    tmp_path: Path, home: Path
) -> None:
    """A missing file gets the one key, and a second run changes nothing.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role writes to.
    """
    _harness(tmp_path).idempotence(_enabled(home))

    document = json.loads((home / ".claude/settings.json").read_text("utf-8"))
    assert document == {"permissions": {"denyInsteadOfPrompting": True}}, document


def test_existing_permissions_and_settings_survive(tmp_path: Path, home: Path) -> None:
    """Only the one key is added; rules, hooks and the file's mode remain.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role writes to.
    """
    settings = home / ".claude/settings.json"
    settings.write_text(json.dumps(_EXISTING), encoding="utf-8")
    settings.chmod(0o640)

    _harness(tmp_path).idempotence(_enabled(home))

    expected = json.loads(json.dumps(_EXISTING))
    expected["permissions"]["denyInsteadOfPrompting"] = True
    document = json.loads(settings.read_text("utf-8"))
    assert document == expected, document
    mode = settings.stat().st_mode & 0o777
    assert mode == 0o640, oct(mode)


def test_the_role_leaves_claude_alone_by_default(tmp_path: Path, home: Path) -> None:
    """Without the switch no version is read and no file is written.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role reads.
    """
    (home / ".bun/bin/claude").unlink()

    result = _harness(tmp_path).converge(variables(home))

    assert result.is_successful(), result
    assert not (home / ".claude/settings.json").exists(), result


def test_the_runtime_switch_turns_the_setting_off_too(
    tmp_path: Path, home: Path
) -> None:
    """With runtime configuration disabled nothing is read or written.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role reads.
    """
    (home / ".bun/bin/claude").unlink()

    result = _harness(tmp_path).converge(
        _enabled(home, agent_tools_run_runtime_config=False)
    )

    assert result.is_successful(), result
    assert not (home / ".claude/settings.json").exists(), result


@pytest.mark.parametrize(
    "seed",
    [
        '{"permissions": {"allow": [',
        '{"permissions": ["Bash"]}',
        '{"permissions": null}',
        '["permissions"]',
    ],
    ids=("malformed", "permissions-is-a-list", "permissions-is-null", "root-is-a-list"),
)
def test_a_document_that_cannot_be_merged_is_refused_untouched(
    tmp_path: Path, home: Path, seed: str
) -> None:
    """The run fails and the owner's bytes stay as they were.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role reads.
    seed : str
        Settings the role cannot merge into.
    """
    settings = home / ".claude/settings.json"
    settings.write_text(seed, encoding="utf-8")

    result = _harness(tmp_path).converge(_enabled(home))

    assert isinstance(result, FailedRoleResult), result
    assert settings.read_text("utf-8") == seed, "the file must not change"


@pytest.mark.parametrize("version", ["2.1.318", None], ids=("older", "absent"))
def test_a_claude_that_cannot_honour_the_setting_fails_the_run(
    tmp_path: Path, home: Path, version: str | None
) -> None:
    """Nothing is written for a Claude Code that would ignore it.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role reads.
    version : str | None
        The installed version, or ``None`` for no Claude Code at all.
    """
    if version is None:
        (home / ".bun/bin/claude").unlink()
    else:
        _claude(home, version)

    result = _harness(tmp_path).converge(_enabled(home))

    assert isinstance(result, FailedRoleResult), result
    assert not (home / ".claude/settings.json").exists(), result


@pytest.mark.parametrize("installed", [True, False], ids=("present", "not-yet"))
def test_check_mode_previews_without_writing(
    tmp_path: Path, home: Path, *, installed: bool
) -> None:
    """A dry run reports the change, even before Claude Code is installed.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role reads.
    installed : bool
        Whether Claude Code is present yet.
    """
    if not installed:
        (home / ".bun/bin/claude").unlink()

    result = _harness(tmp_path).check(_enabled(home))

    assert result.is_successful(), result
    assert result.changed_count == 1, result
    assert not (home / ".claude/settings.json").exists(), result


@pytest.mark.parametrize("check", [False, True], ids=("run", "check"))
def test_an_installed_claude_that_cannot_report_its_version_fails(
    tmp_path: Path, home: Path, *, check: bool
) -> None:
    """A preview skips the check only when there is no Claude Code at all.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role reads.
    check : bool
        Whether the run is a preview.
    """
    (home / ".bun/bin/claude").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    harness = _harness(tmp_path)
    run = harness.check if check else harness.converge

    result = run(_enabled(home))

    assert isinstance(result, FailedRoleResult), result
    assert not (home / ".claude/settings.json").exists(), result


def test_an_integer_in_place_of_the_boolean_is_corrected(
    tmp_path: Path, home: Path
) -> None:
    """A hand-edited ``1`` is not the setting being on.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role writes to.
    """
    settings = home / ".claude/settings.json"
    settings.write_text(
        '{"permissions": {"denyInsteadOfPrompting": 1}}', encoding="utf-8"
    )

    _harness(tmp_path).idempotence(_enabled(home))

    document = json.loads(settings.read_text("utf-8"))
    assert document["permissions"]["denyInsteadOfPrompting"] is True, document


def test_a_configuration_directory_override_receives_the_setting(
    tmp_path: Path, home: Path
) -> None:
    """The setting follows the directory the owner's sessions read.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role writes to.
    """
    config_dir = home / "elsewhere"

    result = _harness(tmp_path).converge(
        _enabled(home, agent_tools_claude_config_dir=str(config_dir))
    )

    assert result.is_successful(), result
    assert (config_dir / "settings.json").is_file(), result
    assert not (home / ".claude/settings.json").exists(), result


def test_the_users_guide_rollback_removes_only_the_key(tmp_path: Path) -> None:
    """The published rollback task runs and keeps the rest of the file.

    Parameters
    ----------
    tmp_path : Path
        Stands in for the owner's Claude Code directory.
    """
    guide = (REPO_ROOT / "docs/users-guide.md").read_text(encoding="utf-8")
    marker = "<!-- tested-example: claude-prompt-denial-rollback -->\n```yaml\n"
    assert guide.count(marker) == 1, "the example must be marked exactly once"
    (task,) = yaml.safe_load(guide.split(marker)[1].split("\n```\n")[0])
    settings = tmp_path / "settings.json"
    settings.write_text(
        '{"permissions": {"allow": ["Read"], "denyInsteadOfPrompting": true}}',
        encoding="utf-8",
    )

    run_module(
        json_file, {**task["df12.agent_configs.json_file"], "path": str(settings)}
    )

    document = json.loads(settings.read_text(encoding="utf-8"))
    assert document == {"permissions": {"allow": ["Read"]}}, document
