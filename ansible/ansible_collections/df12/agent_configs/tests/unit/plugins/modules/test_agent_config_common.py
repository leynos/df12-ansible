"""Test common agent configuration module utilities."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common,
)


@dataclasses.dataclass(frozen=True, slots=True)
class RelativeConfigCase:
    """One resolve_relative_config_file expectation."""

    subagent_parts: tuple[str, ...]
    config_parts: tuple[str, ...]
    expect_relative: bool
    expected_value: str | None


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            RelativeConfigCase(
                subagent_parts=(".codex", "agents", "reviewer.toml"),
                config_parts=(".codex", "config.toml"),
                expect_relative=True,
                expected_value=str(Path("agents") / "reviewer.toml"),
            ),
            id="inside-config-dir",
        ),
        pytest.param(
            RelativeConfigCase(
                subagent_parts=("shared", "reviewer.toml"),
                config_parts=(".codex", "config.toml"),
                expect_relative=False,
                expected_value=None,
            ),
            id="outside-config-dir",
        ),
        pytest.param(
            RelativeConfigCase(
                subagent_parts=(".codex", "agents", "bot.toml"),
                config_parts=(".codex", "config.toml"),
                expect_relative=True,
                expected_value=str(Path("agents") / "bot.toml"),
            ),
            id="second-agent-inside",
        ),
        pytest.param(
            RelativeConfigCase(
                subagent_parts=("other", "bot.toml"),
                config_parts=(".codex", "config.toml"),
                expect_relative=False,
                expected_value=None,
            ),
            id="sibling-outside",
        ),
    ],
)
def test_resolve_relative_config_file_parametrized(
    tmp_path: Path,
    case: RelativeConfigCase,
) -> None:
    """Paths inside config dir must be relative; outside paths must be absolute."""
    subagent_path = tmp_path.joinpath(*case.subagent_parts)
    config_path = tmp_path.joinpath(*case.config_parts)

    result = agent_config_common.resolve_relative_config_file(
        str(subagent_path), str(config_path)
    )

    if case.expect_relative:
        assert not Path(result).is_absolute(), f"expected relative path, got {result!r}"
        assert result == case.expected_value, (
            "expected result to equal case.expected_value"
        )
    else:
        assert Path(result).is_absolute(), f"expected absolute path, got {result!r}"
        assert result == str(subagent_path), (
            "expected result to equal str(subagent_path)"
        )
