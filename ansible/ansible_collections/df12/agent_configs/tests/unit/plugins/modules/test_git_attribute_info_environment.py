"""Environment contracts for the ``git_attribute_info`` module.

These tests pin what the module does with the process environment it inherits
and confirm that neither normal nor check mode touches the work tree. The
resolution rules themselves live in ``test_git_attribute_info``; the process
boundary failures live in ``test_git_attribute_info_failures``.
"""

from __future__ import annotations

import os
import subprocess
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.modules import (
    git_attribute_info,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    run_module,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.test_git_attribute_info import (
    _observation_map,
    _repository,
)

if typ.TYPE_CHECKING:
    import pytest


def test_git_attribute_info_is_read_only_in_normal_and_check_mode(
    git_config_home: Path, tmp_path: Path
) -> None:
    """Neither pass writes the work tree, reports a change or confuses attributes."""
    repository = _repository(tmp_path / "repo", ["a.rs"])
    attributes = repository / ".gitattributes"
    attributes.write_text("*.rs merge=weave\n")
    queries = [
        {
            "id": "repo",
            "repository": str(repository),
            "paths": ["a.rs"],
            "attributes": ["merge", "diff"],
        }
    ]
    before = {
        path.relative_to(repository).as_posix(): path.read_bytes()
        for path in repository.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(repository).parts
    }

    normal = run_module(git_attribute_info, {"queries": queries})
    checked = run_module(
        git_attribute_info, {"queries": queries, "_ansible_check_mode": True}
    )

    assert normal["changed"] is False and checked["changed"] is False, (
        "normal and check mode must both report changed=False"
    )
    assert checked["observations"] == normal["observations"], (
        "check mode must answer the same query as normal mode"
    )
    # Both attributes are pinned by name and position: a cross-assignment of
    # merge and diff would otherwise agree with itself in both modes.
    for result in (normal, checked):
        observations = typ.cast("list[dict[str, str]]", result["observations"])
        assert [
            (item["attribute"], item["state"], item["value"]) for item in observations
        ] == [
            ("merge", "value", "weave"),
            ("diff", "unspecified", "unspecified"),
        ], "each attribute must keep its own result in query order"
    after = {
        path.relative_to(repository).as_posix(): path.read_bytes()
        for path in repository.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(repository).parts
    }
    assert after == before, "the module must not create or rewrite work-tree files"
    assert attributes.read_text() == "*.rs merge=weave\n", (
        "the module must never rewrite an attributes file"
    )


def test_git_attribute_info_ignores_inherited_repository_redirects(
    git_config_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An inherited location variable must not redirect ``git -C`` elsewhere."""
    requested = _repository(tmp_path / "requested", ["a.rs"])
    (requested / ".gitattributes").write_text("*.rs merge=requested\n")
    other = _repository(tmp_path / "other", ["a.rs"])
    (other / ".gitattributes").write_text("*.rs merge=other\n")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    monkeypatch.setenv("GIT_COMMON_DIR", str(other / ".git"))

    result = run_module(
        git_attribute_info,
        {
            "queries": [
                {
                    "id": "repo",
                    "repository": str(requested),
                    "paths": ["a.rs"],
                    "attributes": ["merge"],
                }
            ]
        },
    )

    assert _observation_map(result) == {
        ("repo", "a.rs", "merge"): ("value", "requested")
    }, "the named repository must govern, not the inherited location variables"


def test_git_attribute_info_honours_an_inherited_alternate_index(
    git_config_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An inherited index answers as Git would answer under that environment.

    Git reads attributes from the index when the work tree holds no
    ``.gitattributes`` of its own. ``GIT_INDEX_FILE`` does not select another
    repository, so the module keeps it and reports the same answer Git gives
    for the named repository.
    """
    repository = _repository(tmp_path / "repo", ["a.rs"])
    (repository / ".gitattributes").write_text("*.rs merge=indexonly\n")
    alternate = tmp_path / "alternate.index"
    subprocess.run(
        ["git", "-C", str(repository), "add", ".gitattributes"],
        check=True,
        env={**os.environ, "GIT_INDEX_FILE": str(alternate)},
    )
    (repository / ".gitattributes").unlink()
    monkeypatch.setenv("GIT_INDEX_FILE", str(alternate))

    result = run_module(
        git_attribute_info,
        {
            "queries": [
                {
                    "id": "repo",
                    "repository": str(repository),
                    "paths": ["a.rs"],
                    "attributes": ["merge"],
                }
            ]
        },
    )

    assert _observation_map(result) == {
        ("repo", "a.rs", "merge"): ("value", "indexonly")
    }, "the named repository must answer through the inherited index Git reads"


def test_git_attribute_info_honours_an_inherited_attribute_source(
    git_config_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tree-ish in the environment is honoured, as ``git check-attr`` does."""
    repository = _repository(tmp_path / "repo", ["a.rs"])
    attributes = repository / ".gitattributes"
    attributes.write_text("*.rs merge=committed\n")
    subprocess.run(["git", "-C", str(repository), "add", ".gitattributes"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repository),
            "-c",
            "user.email=observer@example.invalid",
            "-c",
            "user.name=Observer",
            "commit",
            "--quiet",
            "--message",
            "committed attributes",
        ],
        check=True,
    )
    attributes.write_text("*.rs merge=worktree\n")
    monkeypatch.setenv("GIT_ATTR_SOURCE", "HEAD")

    result = run_module(
        git_attribute_info,
        {
            "queries": [
                {
                    "id": "repo",
                    "repository": str(repository),
                    "paths": ["a.rs"],
                    "attributes": ["merge"],
                }
            ]
        },
    )

    assert _observation_map(result) == {
        ("repo", "a.rs", "merge"): ("value", "committed")
    }, "a tree-ish named by the environment must govern as Git applies it"


def test_a_redirect_and_an_attribute_source_are_handled_independently(
    git_config_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The named repository governs, and its inherited attribute source answers."""
    requested = _repository(tmp_path / "requested", ["a.rs"])
    attributes = requested / ".gitattributes"
    attributes.write_text("*.rs merge=requested-committed\n")
    subprocess.run(["git", "-C", str(requested), "add", ".gitattributes"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(requested),
            "-c",
            "user.email=observer@example.invalid",
            "-c",
            "user.name=Observer",
            "commit",
            "--quiet",
            "--message",
            "committed attributes",
        ],
        check=True,
    )
    attributes.write_text("*.rs merge=requested-worktree\n")
    other = _repository(tmp_path / "other", ["a.rs"])
    (other / ".gitattributes").write_text("*.rs merge=other\n")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    monkeypatch.setenv("GIT_ATTR_SOURCE", "HEAD")

    result = run_module(
        git_attribute_info,
        {
            "queries": [
                {
                    "id": "repo",
                    "repository": str(requested),
                    "paths": ["a.rs"],
                    "attributes": ["merge"],
                }
            ]
        },
    )

    assert _observation_map(result) == {
        ("repo", "a.rs", "merge"): ("value", "requested-committed")
    }, "the requested repository and its inherited source must both govern"
