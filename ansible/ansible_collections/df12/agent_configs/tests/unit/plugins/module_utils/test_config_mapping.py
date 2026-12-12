"""Tests for pure mapping transformations shared by configuration domains."""

from __future__ import annotations

from ansible_collections.df12.agent_configs.plugins.module_utils.config_mapping import (
    clean_dict,
)


def test_clean_dict_removes_none_without_mutating_the_input() -> None:
    """Only None-valued entries are dropped, and the source mapping is untouched."""
    source = {"command": "serve", "enabled": False, "timeout": None}

    result = clean_dict(source)

    assert result == {"command": "serve", "enabled": False}, (
        "clean_dict must preserve falsey values while dropping None"
    )
    assert source == {"command": "serve", "enabled": False, "timeout": None}, (
        "clean_dict must not mutate its source mapping"
    )
    assert result is not source, "clean_dict must return a new dictionary"
