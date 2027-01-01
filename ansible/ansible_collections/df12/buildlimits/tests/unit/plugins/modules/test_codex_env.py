"""How the handover tells Codex's ignored ``env`` table from other keys."""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.buildlimits.plugins.module_utils.codex_env import (
    ignored_addresses,
    refuse_ignored,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_files import (
    split_key,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_handover import (
    Entry,
    HandoverError,
    Setting,
    plan_restore,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


_CODEX: str = "/h/.codex/config.toml"
# The writer reads a backslash before a character as that character.
_ESCAPED: str = r"e\nv.RUSTC_WRAPPER"


def test_an_escaped_spelling_of_the_ignored_table_is_refused() -> None:
    """The refusal splits a key as the writer does."""
    assert split_key(_ESCAPED)[0] == "env", "the writer lands in the env table"

    with pytest.raises(HandoverError, match=r"shell_environment_policy\.set"):
        refuse_ignored([Setting(_CODEX, "toml", _ESCAPED, "/adapter")])


def test_an_escaped_recorded_key_is_removed_not_restored() -> None:
    """Retirement judges a recorded key the same way."""
    entry = Entry(_CODEX, "toml", _ESCAPED, "/previous", "/adapter")

    changes, _warnings = plan_restore(
        [entry], {entry.address: "/adapter"}, ignored=ignored_addresses([entry])
    )

    assert [change.state for change in changes] == ["absent"], changes


@pytest.mark.parametrize(
    "path", ["/h/.codex/side/../config.toml", "/h/.codex//./config.toml"]
)
def test_another_spelling_of_the_path_is_the_same_file(path: str) -> None:
    """The path is classified in its normal form."""
    with pytest.raises(HandoverError, match=r"shell_environment_policy\.set"):
        refuse_ignored([Setting(path, "toml", "env.A", "/adapter")])


def test_an_ignored_entry_whose_prior_is_the_managed_value_is_removed() -> None:
    """Nothing reads the table, so an equal earlier value does not keep it."""
    entry = Entry(_CODEX, "toml", "env.A", "/adapter", "/adapter")

    changes, _warnings = plan_restore(
        [entry], {entry.address: "/adapter"}, ignored=ignored_addresses([entry])
    )

    assert [change.state for change in changes] == ["absent"], changes


def test_a_parent_step_after_a_link_is_followed_not_collapsed(tmp_path: Path) -> None:
    """``side/..`` is the parent of where ``side`` leads."""
    (tmp_path / ".codex").mkdir()
    (tmp_path / "elsewhere/deeper").mkdir(parents=True)
    (tmp_path / ".codex/side").symlink_to(tmp_path / "elsewhere/deeper")
    path = f"{tmp_path}/.codex/side/../config.toml"

    refuse_ignored([Setting(path, "toml", "env.A", "/adapter")])


def test_an_escaped_dot_does_not_name_the_ignored_table() -> None:
    r"""``env\\.x`` is one key named ``env.x``, outside the table."""
    refuse_ignored([Setting(_CODEX, "toml", r"env\.x", "/adapter")])


def test_a_malformed_key_in_a_setting_is_refused() -> None:
    """It cannot be told where such a key would be written."""
    with pytest.raises(HandoverError, match="empty component"):
        refuse_ignored([Setting(_CODEX, "toml", "env..X", "/adapter")])


def test_a_malformed_recorded_key_is_not_judged() -> None:
    """A bad record of an absent file must not stop the run."""
    entry = Entry(_CODEX, "toml", "env..X", None, "/adapter")

    assert ignored_addresses([entry]) == frozenset(), "left to the reader"


@pytest.mark.parametrize("path", [_CODEX, "/h/.claude/settings.json"])
def test_a_json_key_is_not_split_as_a_toml_key(path: str) -> None:
    """The TOML rules apply to TOML items only."""
    refuse_ignored([Setting(path, "json", "env..X", "/adapter")])
