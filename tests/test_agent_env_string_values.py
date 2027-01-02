"""Claude Code reads ``env`` values as text, so the roles must write text.

With native Jinja types, a templated ``"45"`` becomes the number 45 on its way
into a module argument. These tests run the roles that write the ``env`` block
of ``~/.claude/settings.json`` and check the JSON type of what they stored.
"""

from __future__ import annotations

import json
import tomllib
import typing as typ

from codex_config_support import harness_for, variables
from handover_role_support import NOTDEADYET, make_harness, seed_home
from hypothesis import given, settings
from hypothesis import strategies as st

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
    """Managed values become text; an entry added by hand is not touched.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role writes to.
    """
    (home / ".claude/settings.json").write_text(
        json.dumps({"env": {"RUSTC_HEARTBEAT_SECS": 45, "CUSTOM": 1}}),
        encoding="utf-8",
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
    custom = env.pop("CUSTOM")
    assert (type(custom), custom) == (int, 1), "an unmanaged entry was rewritten"
    assert all(type(value) is str for value in env.values()), env


def test_the_handover_keeps_every_agent_value_as_text(tmp_path: Path) -> None:
    """Numeric and boolean text reaches Claude's and Codex's files as text.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the home and runner files.
    """
    home = seed_home(tmp_path)
    (home / ".codex").mkdir()
    (home / ".codex/config.toml").write_text("", encoding="utf-8")
    values = {
        "BUILD_LIMITS_HEARTBEAT_SECS": "45",
        "MOLD_JOBS": "1",
        "BUILD_LIMITS_ENABLED": "True",
        "RUSTC_WRAPPER": str(home / ".local/bin/build-limits-rustc"),
    }
    targets = (
        (".claude/settings.json", "json", "env"),
        (".codex/config.toml", "toml", "shell_environment_policy.set"),
    )
    settings = [
        {
            "path": str(home / path),
            "format": form,
            "key": f"{table}.{name}",
            "value": value,
            # Claude's settings are seeded with the wrapper being taken over.
            "replaceable": [NOTDEADYET],
        }
        for path, form, table in targets
        for name, value in values.items()
    ]

    result = make_harness(tmp_path).converge({
        "ansible_env": {"HOME": str(home)},
        "handover_settings": settings,
        "handover_record": str(home / ".local/state/handover.json"),
        "handover_systemctl": str(home / "bin/systemctl"),
    })

    assert result.is_successful(), result
    codex = tomllib.loads((home / ".codex/config.toml").read_text(encoding="utf-8"))
    for written in (_claude_env(home), codex["shell_environment_policy"]["set"]):
        assert {name: written[name] for name in values} == values, written
        assert all(type(value) is str for value in written.values()), written


def test_the_handover_repairs_a_value_it_once_stored_as_a_boolean(
    tmp_path: Path,
) -> None:
    """A recorded ``"True"`` held as ``true`` becomes text again, once.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the home and runner files.
    """
    home = seed_home(tmp_path)
    settings = home / ".claude/settings.json"
    role_variables: dict[str, object] = {
        "ansible_env": {"HOME": str(home)},
        "handover_settings": [
            {
                "path": str(settings),
                "format": "json",
                "key": "env.BUILD_LIMITS_ENABLED",
                "value": "True",
            }
        ],
        "handover_record": str(home / ".local/state/handover.json"),
        "handover_systemctl": str(home / "bin/systemctl"),
    }
    harness = make_harness(tmp_path)
    first = harness.converge(role_variables)
    assert first.is_successful(), first
    document = json.loads(settings.read_text(encoding="utf-8"))
    document["env"]["BUILD_LIMITS_ENABLED"] = True
    settings.write_text(json.dumps(document), encoding="utf-8")

    harness.idempotence(role_variables)

    assert _claude_env(home)["BUILD_LIMITS_ENABLED"] == "True", _claude_env(home)


# Scalars that a variable file can hold, and texts that look like other types.
_SCALARS: typ.Final = st.one_of(
    st.integers(min_value=-(2**31), max_value=2**31),
    st.floats(allow_nan=False, allow_infinity=False),
    st.booleans(),
    st.sampled_from(["1e3", "0x1F", "yes", "null", "1.0", "True", "45", "None"]),
)
_VALUES: typ.Final = st.lists(_SCALARS, min_size=4, max_size=8)


# Each example converges both roles, which took 28 to 37 s at a load average of
# about 19 (98 s for three), so three is what the suite can afford. The tests
# above cover named values.
@settings(max_examples=3, deadline=None)
@given(values=_VALUES)
def test_every_managed_env_value_is_stored_as_its_text(
    tmp_path_factory: pytest.TempPathFactory, values: list[object]
) -> None:
    """Whatever the input's type, both roles store the text Jinja makes of it.

    Each example converges the roles once with several keys, because a role run
    costs far more than a key. Three examples is the floor: Hypothesis tries the
    simplest input first, so three leaves two generated mixes of values, and
    fewer would leave at most one.

    Parameters
    ----------
    tmp_path_factory : pytest.TempPathFactory
        Supplies a fresh directory for each example.
    values : list[object]
        The values to configure.
    """
    tmp_path = tmp_path_factory.mktemp("env")
    named = {f"VALUE_{index}": value for index, value in enumerate(values)}
    expected = {name: str(value) for name, value in named.items()}
    _assert_sccache_user_stores(tmp_path / "sccache", named, expected)
    _assert_handover_stores(tmp_path / "handover", named, expected)


def _assert_sccache_user_stores(
    directory: Path, named: dict[str, object], expected: dict[str, str]
) -> None:
    """Check the Claude ``env`` block that ``sccache_user`` writes."""
    home = directory / "owner"
    (home / ".claude").mkdir(parents=True)
    helper = home / "git/agent-helper-scripts/notdeadyet"
    helper.parent.mkdir(parents=True)
    helper.write_text("#!/bin/sh\n", encoding="utf-8")
    (home / ".claude/settings.json").write_text(
        json.dumps({"env": {"CUSTOM": named["VALUE_0"]}}), encoding="utf-8"
    )
    extra = [{"key": name, "value": value} for name, value in named.items()]

    result = harness_for(directory, "sccache_user").converge(
        variables(home, sccache_user_claude_extra_env_vars=extra)
    )

    assert result.is_successful(), result
    env = _claude_env(home)
    assert {name: env[name] for name in named} == expected, env
    custom = env["CUSTOM"]
    assert (type(custom), custom) == (type(named["VALUE_0"]), named["VALUE_0"]), (
        "an unmanaged entry was rewritten"
    )


def _assert_handover_stores(
    directory: Path, named: dict[str, object], expected: dict[str, str]
) -> None:
    """Check the Claude and Codex tables that the handover writes."""
    directory.mkdir()
    home = seed_home(directory)
    (home / ".codex").mkdir()
    (home / ".codex/config.toml").write_text(
        "[shell_environment_policy.set]\nCUSTOM = 1\n", encoding="utf-8"
    )
    targets = (
        (".claude/settings.json", "json", "env"),
        (".codex/config.toml", "toml", "shell_environment_policy.set"),
    )
    handover_settings = [
        {
            "path": str(home / path),
            "format": form,
            "key": f"{table}.{name}",
            "value": value,
        }
        for path, form, table in targets
        for name, value in named.items()
    ]

    result = make_harness(directory).converge({
        "ansible_env": {"HOME": str(home)},
        "handover_settings": handover_settings,
        "handover_record": str(home / ".local/state/handover.json"),
        "handover_systemctl": str(home / "bin/systemctl"),
    })

    assert result.is_successful(), result
    codex = tomllib.loads((home / ".codex/config.toml").read_text(encoding="utf-8"))
    table = codex["shell_environment_policy"]["set"]
    assert table.pop("CUSTOM") == 1, "an unmanaged entry was rewritten"
    assert {name: table[name] for name in named} == expected, table
    env = _claude_env(home)
    assert {name: env[name] for name in named} == expected, env
