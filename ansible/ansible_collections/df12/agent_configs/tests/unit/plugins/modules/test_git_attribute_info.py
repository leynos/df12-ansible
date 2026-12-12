"""Behavioural tests for the ``git_attribute_info`` module against real Git.

These tests build isolated repositories and an isolated Git home, then let the
module run Git itself. They pin attribute precedence, every named state, request
identity correlation, check-mode read-only behaviour and the literal path
handling the module promises. Process batching lives in
``test_git_attribute_info_batching.py`` and injected process failures in
``test_git_attribute_info_failures.py``.
"""

from __future__ import annotations

import collections.abc as cabc
import subprocess
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    git_attribute_info,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
)

# Git's own precedence is the contract this table pins, so the complete expected
# resolution is named rather than inlined in the assertion.
PRECEDENCE_OBSERVATIONS = {
    ("primary", "a.rs", "merge"): ("value", "text"),
    ("primary", "a.py", "merge"): ("unset", "unset"),
    ("primary", "a.md", "merge"): ("set", "set"),
    ("primary", "a.txt", "merge"): ("unspecified", "unspecified"),
    ("primary", "b.py", "merge"): ("value", "info"),
    ("primary", "a.empty", "merge"): ("value", ""),
    ("secondary", "a.rs", "merge"): ("value", "weave"),
}

# The literal-path contract: a tilde and a dollar reach Git exactly as written,
# so the values come from the per-directory and repository attributes.
LITERAL_PATH_OBSERVATIONS = {
    ("literal", "$HOME.rs", "merge"): ("value", "dollar"),
    ("literal", "~/a.rs", "merge"): ("value", "tilde"),
}

# Git's protocol prints the same field for a named state and for an attribute
# assigned that literal string. This table pins what the module can honestly
# report for the literal assignments: the named state, with no claim that the
# attribute was negated or left unspecified.
LITERAL_NAMED_STATE_OBSERVATIONS = {
    ("named", "a.u", "merge"): ("unset", "unset"),
    ("named", "a.s", "merge"): ("set", "set"),
    ("named", "a.n", "merge"): ("unspecified", "unspecified"),
}

# Real Git must answer each path whose name holds a separator that a line- or
# space-based protocol would lose. Each directory assigns a distinct value, so
# a cross-assignment between paths or attributes cannot agree with itself.
SEPARATOR_PATH_OBSERVATIONS = {
    ("separators", "with space/a.rs", "merge"): ("value", "space"),
    ("separators", "with space/a.rs", "diff"): ("set", "set"),
    ("separators", "with\ttab/a.rs", "merge"): ("value", "tab"),
    ("separators", "with\ttab/a.rs", "diff"): ("unset", "unset"),
    ("separators", "with\nnewline/a.rs", "merge"): ("unset", "unset"),
    ("separators", "with\nnewline/a.rs", "diff"): ("set", "set"),
}

SEPARATOR_PATHS = ["with space/a.rs", "with\ttab/a.rs", "with\nnewline/a.rs"]


def _repository(path: Path, files: cabc.Iterable[str] = ()) -> Path:
    """Initialise a Git work tree at *path* and create *files* inside it.

    Returns
    -------
    Path
        The repository root.
    """
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "--quiet", str(path)], check=True)
    for name in files:
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
    return path


def _observation_map(
    result: dict[str, object],
) -> dict[tuple[str, str, str], tuple[str, str]]:
    """Index observations by query identity, path and attribute.

    Returns
    -------
    dict[tuple[str, str, str], tuple[str, str]]
        ``(query, path, attribute)`` mapped to ``(state, value)``. The
        attribute is part of the key so a multi-attribute query keeps every
        result instead of only the last one for a path.
    """
    observations = typ.cast("list[dict[str, str]]", result["observations"])
    return {
        (item["query"], item["path"], item["attribute"]): (
            item["state"],
            item["value"],
        )
        for item in observations
    }


def test_git_attribute_info_reports_states_and_precedence(
    git_config_home: Path, tmp_path: Path
) -> None:
    """Repository files override global ones and every state stays distinct."""
    (git_config_home / "attributes").write_text("*.rs merge=weave\n")
    primary = _repository(
        tmp_path / "primary",
        ["a.rs", "a.py", "a.md", "a.txt", "b.py", "a.empty"],
    )
    (primary / ".gitattributes").write_text(
        "*.rs merge=text\n*.py -merge\n*.md merge\n*.empty merge=\n"
    )
    (primary / ".git" / "info" / "attributes").write_text("b.py merge=info\n")
    secondary = _repository(tmp_path / "secondary", ["a.rs"])

    result = run_module(
        git_attribute_info,
        {
            "queries": [
                {
                    "id": "primary",
                    "repository": str(primary),
                    "paths": ["a.rs", "a.py", "a.md", "a.txt", "b.py", "a.empty"],
                    "attributes": ["merge"],
                },
                {
                    "id": "secondary",
                    "repository": str(secondary),
                    "paths": ["a.rs"],
                    "attributes": ["merge"],
                },
            ]
        },
    )

    assert result["changed"] is False, "a read-only query must report changed=False"
    assert _observation_map(result) == PRECEDENCE_OBSERVATIONS, (
        "the module must report Git's own precedence and every named state"
    )


def test_git_attribute_info_restores_caller_order_across_groups(
    git_config_home: Path, tmp_path: Path
) -> None:
    """A query interleaved with another repository keeps its caller position."""
    primary = _repository(tmp_path / "primary", ["a.rs", "c.rs"])
    secondary = _repository(tmp_path / "secondary", ["b.rs"])

    result = run_module(
        git_attribute_info,
        {
            "queries": [
                {
                    "id": "first",
                    "repository": str(primary),
                    "paths": ["a.rs"],
                    "attributes": ["merge"],
                },
                {
                    "id": "second",
                    "repository": str(secondary),
                    "paths": ["b.rs"],
                    "attributes": ["merge"],
                },
                {
                    "id": "third",
                    "repository": str(primary),
                    "paths": ["c.rs"],
                    "attributes": ["merge"],
                },
            ]
        },
    )

    observations = typ.cast("list[dict[str, str]]", result["observations"])
    assert [item["query"] for item in observations] == ["first", "second", "third"], (
        "coalescing must not reorder an interleaved request in the result"
    )


def test_git_attribute_info_reports_literal_named_state_assignments(
    git_config_home: Path, tmp_path: Path
) -> None:
    """A literal named-state value is reported as that state, without guessing."""
    repository = _repository(tmp_path / "repo", ["a.u", "a.s", "a.n"])
    (repository / ".gitattributes").write_text(
        "*.u merge=unset\n*.s merge=set\n*.n merge=unspecified\n"
    )

    result = run_module(
        git_attribute_info,
        {
            "queries": [
                {
                    "id": "named",
                    "repository": str(repository),
                    "paths": ["a.u", "a.s", "a.n"],
                    "attributes": ["merge"],
                }
            ]
        },
    )

    assert _observation_map(result) == LITERAL_NAMED_STATE_OBSERVATIONS, (
        "Git prints one field for both cases, so the module must report that "
        "field rather than invent a distinction"
    )


def test_git_attribute_info_treats_paths_literally(
    git_config_home: Path, tmp_path: Path
) -> None:
    """A tilde directory and a dollar-bearing file name are not expanded."""
    repository = _repository(tmp_path / "repo", ["$HOME.rs", "~/a.rs"])
    (repository / ".gitattributes").write_text("*.rs merge=dollar\n")
    (repository / "~" / ".gitattributes").write_text("* merge=tilde\n")

    result = run_module(
        git_attribute_info,
        {
            "queries": [
                {
                    "id": "literal",
                    "repository": str(repository),
                    "paths": ["$HOME.rs", "~/a.rs"],
                    "attributes": ["merge"],
                }
            ]
        },
    )

    assert _observation_map(result) == LITERAL_PATH_OBSERVATIONS, (
        "requested paths must reach Git exactly as written"
    )


def test_git_attribute_info_correlates_paths_with_control_separators(
    git_config_home: Path, tmp_path: Path
) -> None:
    """Real Git must answer each space-, tab- and newline-bearing path exactly."""
    repository = _repository(tmp_path / "repo", SEPARATOR_PATHS)
    (repository / ".gitattributes").write_text("*.rs diff\n")
    (repository / "with space" / ".gitattributes").write_text("* merge=space\n")
    (repository / "with\ttab" / ".gitattributes").write_text(
        "* merge=tab\n*.rs -diff\n"
    )
    (repository / "with\nnewline" / ".gitattributes").write_text("* -merge\n")

    result = run_module(
        git_attribute_info,
        {
            "queries": [
                {
                    "id": "separators",
                    "repository": str(repository),
                    "paths": SEPARATOR_PATHS,
                    "attributes": ["merge", "diff"],
                }
            ]
        },
    )

    assert _observation_map(result) == SEPARATOR_PATH_OBSERVATIONS, (
        "every separator-bearing path must keep its own result for each attribute"
    )
    observations = typ.cast("list[dict[str, str]]", result["observations"])
    assert [item["path"] for item in observations] == [
        path for path in SEPARATOR_PATHS for _attribute in ("merge", "diff")
    ], "each path must be echoed unchanged and in request order"


@pytest.mark.parametrize(
    ("queries", "message"),
    [
        ([], "at least one query group is required"),
        (
            [
                {"id": "q", "repository": "/w", "paths": ["a"], "attributes": ["m"]},
                {"id": "q", "repository": "/w", "paths": ["b"], "attributes": ["m"]},
            ],
            "duplicate query id 'q'",
        ),
        (
            [
                {
                    "id": "q",
                    "repository": "relative",
                    "paths": ["a"],
                    "attributes": ["m"],
                }
            ],
            "must be an absolute path",
        ),
        (
            [{"id": "q", "repository": "/w", "paths": ["a"], "attributes": ["a b"]}],
            "not a valid Git attribute name",
        ),
        (
            [
                {"id": "one", "repository": "/w", "paths": ["a"], "attributes": ["m"]},
                {"id": "two", "repository": "/w", "paths": ["a"], "attributes": ["m"]},
            ],
            "duplicate-path",
        ),
    ],
)
def test_git_attribute_info_rejects_ambiguous_requests(
    queries: object, message: str
) -> None:
    """A request the module cannot answer unambiguously fails the task."""
    assert_module_fails(git_attribute_info, {"queries": queries}, message)
