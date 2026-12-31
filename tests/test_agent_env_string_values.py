"""Claude Code reads ``env`` values as text, so the roles must write text.

With native Jinja types, a templated ``"45"`` becomes the number 45 on its way
into a module argument. These tests run the roles that write the ``env`` block
of ``~/.claude/settings.json`` and check the JSON type of what they stored.
"""

from __future__ import annotations

import json
import typing as typ

from codex_config_support import harness_for, variables
from handover_role_support import make_harness, seed_home

if typ.TYPE_CHECKING:
    from pathlib import Path

    import pytest

pytest_plugins = ("codex_config_support",)


def _claude_env(home: Path) -> dict[str, object]:
    """Return the stored ``env`` block of Claude Code's settings."""
    text = (home / ".claude/settings.json").read_text(encoding="utf-8")
    return json.loads(text)["env"]


def test_sccache_user_writes_every_claude_env_value_as_text(
    tmp_path: Path, home: Path
) -> None:
    """A number left by an earlier release becomes text, then stays put.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role writes to.
    """
    (home / ".claude/settings.json").write_text(
        json.dumps({"env": {"RUSTC_HEARTBEAT_SECS": 45}}), encoding="utf-8"
    )
    extra = [
        {"key": "NUMERIC_TEXT", "value": "7"},
        {"key": "BOOLEAN_TEXT", "value": "True"},
    ]

    harness_for(tmp_path, "sccache_user").idempotence(
        variables(home, sccache_user_claude_extra_env_vars=extra)
    )

    env = _claude_env(home)
    assert env["RUSTC_HEARTBEAT_SECS"] == "45", env
    assert env["NUMERIC_TEXT"] == "7", env
    assert env["BOOLEAN_TEXT"] == "True", env
    assert all(type(value) is str for value in env.values()), env


def test_the_handover_keeps_claude_env_values_as_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A numeric-looking handover value reaches the settings as text.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the home and runner files.
    monkeypatch : pytest.MonkeyPatch
        Pytest's fixture, used to turn native Jinja types on.
    """
    monkeypatch.setenv("ANSIBLE_JINJA2_NATIVE", "True")
    home = seed_home(tmp_path)
    setting = {
        "path": str(home / ".claude/settings.json"),
        "format": "json",
        "key": "env.BUILD_LIMITS_HEARTBEAT_SECS",
        "value": "45",
    }

    result = make_harness(tmp_path).converge(
        {
            "ansible_env": {"HOME": str(home)},
            "handover_settings": [setting],
            "handover_systemctl": str(home / "bin/systemctl"),
        }
    )

    assert result.is_successful(), result
    assert _claude_env(home)["BUILD_LIMITS_HEARTBEAT_SECS"] == "45"
