"""Tests for the shared environment-default reader."""

from __future__ import annotations

import pytest
from ci_environment import environment_default

VARIABLE = "CI_ENVIRONMENT_DEFAULT_TEST"
# The reader only trims and blanks; it never touches the filesystem, so the
# value stands in for a path without naming a real one.
SUMMARY_PATH = "reports/summary.md"


class TestEnvironmentDefault:
    """The blank-is-unset rule the CI helper scripts depend on."""

    def test_reads_a_set_variable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A value is returned as it was set."""
        monkeypatch.setenv(VARIABLE, SUMMARY_PATH)
        assert environment_default(VARIABLE) == SUMMARY_PATH, (
            "A set variable must be returned."
        )

    def test_strips_surrounding_whitespace(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Whitespace around a value is not part of it."""
        monkeypatch.setenv(VARIABLE, f"  {SUMMARY_PATH}\n")
        assert environment_default(VARIABLE) == SUMMARY_PATH, (
            "Surrounding whitespace must be stripped."
        )

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param("", id="empty"),
            pytest.param("   ", id="blank"),
            pytest.param("\t\n", id="other-whitespace"),
        ],
    )
    def test_treats_a_blank_value_as_unset(
        self, monkeypatch: pytest.MonkeyPatch, value: str
    ) -> None:
        """A variable set to blank counts as unset, not as the empty path.

        GitHub Actions leaves a variable defined but empty when a workflow
        writes it from an unset context, so the distinction decides whether a
        default names a real file or ``''``.
        """
        monkeypatch.setenv(VARIABLE, value)
        assert environment_default(VARIABLE) is None, (
            f"A blank value ({value!r}) must read as unset."
        )

    def test_treats_a_missing_variable_as_unset(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An unset variable reads as unset."""
        monkeypatch.delenv(VARIABLE, raising=False)
        assert environment_default(VARIABLE) is None, (
            "An unset variable must read as unset."
        )
