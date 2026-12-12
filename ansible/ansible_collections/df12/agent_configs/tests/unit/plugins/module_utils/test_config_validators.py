"""Test the assertions the resource validators share."""

from __future__ import annotations

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_validators,
)


class TestRequireWhen:
    """The branch-required rule and the sentence it raises."""

    def test_names_the_field_the_selector_and_the_value(self) -> None:
        """A failure reads as the rule, so the operator can act on it."""
        with pytest.raises(
            ValueError,
            match="command is required when transport=stdio name='search' scope='user'",
        ) as exc_info:
            config_validators.require_when(
                {"transport": "stdio", "name": "search", "scope": "user"},
                field="command",
                selector="transport",
                value="stdio",
            )

        assert str(exc_info.value) == (
            "command is required when transport=stdio name='search' scope='user'"
        ), "the message must name the field, the branch and the resource"

    def test_reports_absent_addressing_as_none(self) -> None:
        """A resource with no name yet still produces a readable sentence."""
        with pytest.raises(
            ValueError,
            match="uri is required when type=streamable_http name=None scope=None",
        ) as exc_info:
            config_validators.require_when(
                {}, field="uri", selector="type", value="streamable_http"
            )

        assert str(exc_info.value) == (
            "uri is required when type=streamable_http name=None scope=None"
        ), "absent addressing must read as None rather than be omitted"

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param("present", id="supplied"),
            pytest.param(["arg"], id="list-with-an-entry"),
        ],
    )
    def test_accepts_a_truthy_field(self, value: str | list[str]) -> None:
        """Any supplied value passes, whatever type the module declared."""
        config_validators.require_when(
            {"uri": value}, field="uri", selector="type", value="streamable_http"
        )

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(None, id="absent"),
            pytest.param("", id="empty-string"),
            pytest.param([], id="empty-list"),
        ],
    )
    def test_rejects_a_falsy_field(self, value: str | list[str] | None) -> None:
        """The rule the eight call sites already had is a truthiness test.

        It is preserved rather than tightened to a whitespace strip: a
        whitespace-only value passing here is what each call site did before
        the rule was shared, and changing it would be a behaviour change
        dressed up as an extraction.
        """
        with pytest.raises(ValueError, match="uri is required when type=http"):
            config_validators.require_when(
                {"uri": value}, field="uri", selector="type", value="http"
            )
