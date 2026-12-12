"""Unit tests for the read-only skill layout observation module.

The tests execute the real module entry point against the shared mixed tree and
pin the no-follow classification, request/result correspondence, and state
summary. Validation failures and immutability live in the sibling suites.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import skill_layout_info
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    skill_layout_test_support as support,
)


@pytest.fixture
def mixed_observation(
    tmp_path: Path,
) -> tuple[dict[str, Path], dict[str, object]]:
    """Observe the mixed tree once per assertion group."""
    tree = support.build_tree(tmp_path)
    result = module_test_utils.run_module(
        skill_layout_info, {"groups": support.mixed_groups(tree)}
    )
    return tree, result


def test_mixed_tree_reports_request_correspondence(
    mixed_observation: tuple[dict[str, Path], dict[str, object]],
) -> None:
    """Every observation correlates with its requested group and skill."""
    tree, result = mixed_observation
    assert result["changed"] is False, "observation must never report a change"
    assert result["complete"] is True, "no observation failed in the mixed tree"
    targets = typ.cast("list[dict[str, object]]", result["targets"])
    expected_order = [("main", name) for name in support.SKILL_NAMES] + [
        ("missing-root", "anything"),
        ("file-root", "anything"),
        ("linked-root", "complete"),
        ("duplicate-root", "complete"),
    ]
    assert [
        (target["group"], target["name"]) for target in targets
    ] == expected_order, "flat targets must preserve group and skill input order"
    assert [target["index"] for target in targets[: len(support.SKILL_NAMES)]] == list(
        range(len(support.SKILL_NAMES))
    ), "skill indexes must be their position within the group"
    expected_group_indexes = [0] * len(support.SKILL_NAMES) + [1, 2, 3, 4]
    assert [target["group_index"] for target in targets] == expected_group_indexes, (
        "group indexes must be the group's position"
    )

    for name in support.SKILL_NAMES:
        item = support.target(result, "main", name)
        directory = support.observation(item, "directory")
        marker = support.observation(item, "marker")
        assert item["root"] == str(tree["root"]), "target root must be reported"
        assert directory["path"] == str(tree["root"] / name), (
            "directory path must correlate with the requested target"
        )
        assert marker["path"] == str(tree["root"] / name / "SKILL.md"), (
            "marker path must correlate with the requested target"
        )

    duplicate = support.target(result, "duplicate-root", "complete")
    assert duplicate["group_index"] == 4, (
        "the same root requested twice must be observed independently"
    )
    assert support.observation(duplicate, "directory")["type"] == "directory", (
        "the duplicated root must still observe a real directory"
    )


def test_mixed_tree_classifies_types_without_following_links(
    mixed_observation: tuple[dict[str, Path], dict[str, object]],
) -> None:
    """Mixed entries classify without following links."""
    tree, result = mixed_observation
    _assert_marker_shapes(tree, result)
    _assert_directory_shapes(tree, result)
    _assert_root_shapes(result)


def _assert_marker_shapes(tree: dict[str, Path], result: dict[str, object]) -> None:
    """Pin the marker classification for each marker variation."""
    complete = support.target(result, "main", "complete")
    assert support.observation(complete, "directory")["type"] == "directory", (
        "a complete skill must have a real directory"
    )
    assert support.observation(complete, "marker")["type"] == "file", (
        "a complete skill must have a regular SKILL.md"
    )

    missing_marker = support.target(result, "main", "missing-marker")
    assert support.observation(missing_marker, "directory")["state"] == "present", (
        "a markerless skill must still report its directory"
    )
    assert support.observation(missing_marker, "marker")["state"] == "absent", (
        "a missing marker must be reported as absent"
    )

    marker_directory = support.target(result, "main", "marker-directory")
    assert support.observation(marker_directory, "marker")["state"] == "present", (
        "a marker-shaped directory exists"
    )
    assert support.observation(marker_directory, "marker")["type"] == "directory", (
        "a directory at the marker path is not a regular file"
    )

    marker_symlink = support.target(result, "main", "marker-symlink")
    link = support.observation(marker_symlink, "marker")
    assert (link["state"], link["type"], link["islnk"]) == (
        "present",
        "symlink",
        True,
    ), "a symlinked marker must never be reported as a regular file"
    assert link["link_target"] == str(tree["marker_target"]), (
        "a marker symlink must report the target it names"
    )

    marker_dangling = support.target(result, "main", "marker-dangling")
    dangling = support.observation(marker_dangling, "marker")
    assert dangling["type"] == "symlink", "a dangling marker stays a symlink"
    assert dangling["link_target"] == str(tree["absent_marker"]), (
        "a dangling marker must report its unresolvable target"
    )


def _assert_directory_shapes(tree: dict[str, Path], result: dict[str, object]) -> None:
    """Pin the directory classification for each directory variation."""
    directory_symlink = support.target(result, "main", "directory-symlink")
    linked_dir = support.observation(directory_symlink, "directory")
    assert (linked_dir["state"], linked_dir["type"], linked_dir["islnk"]) == (
        "present",
        "symlink",
        True,
    ), "a symlinked skill directory must never be reported as a directory"
    assert linked_dir["link_target"] == str(tree["complete"]), (
        "a directory symlink must report the target it names"
    )
    linked_marker = support.observation(directory_symlink, "marker")
    assert linked_marker["state"] == "unobserved", (
        "a marker beneath a symlinked directory must not be probed"
    )
    assert "symlink" in str(linked_marker["reason"]), (
        "the skip reason must explain the symlinked directory"
    )

    directory_dangling = support.target(result, "main", "directory-dangling")
    dangling_dir = support.observation(directory_dangling, "directory")
    assert dangling_dir["type"] == "symlink", "a dangling directory stays a symlink"
    assert dangling_dir["link_target"] == str(tree["absent_directory"]), (
        "a dangling directory must report its unresolvable target"
    )

    directory_file = support.target(result, "main", "directory-is-file")
    assert support.observation(directory_file, "directory")["type"] == "file", (
        "a regular file at the skill path is not a directory"
    )
    assert support.observation(directory_file, "marker")["state"] == "unobserved", (
        "a marker beneath a regular file must not be probed"
    )

    missing_directory = support.target(result, "main", "missing-directory")
    assert support.observation(missing_directory, "directory")["state"] == "absent", (
        "a missing skill directory must be reported as absent"
    )
    assert support.observation(missing_directory, "marker")["state"] == "unobserved", (
        "a marker beneath an absent directory must not be probed"
    )
    assert "absent" in str(
        support.observation(missing_directory, "marker")["reason"]
    ), "the skip reason must explain the absent directory"


def _assert_root_shapes(result: dict[str, object]) -> None:
    """Pin root observations for missing, file, and linked roots."""
    missing_root = support.target(result, "missing-root", "anything")
    assert support.observation(missing_root, "directory")["state"] == "absent", (
        "a skill beneath a missing root must be absent"
    )

    file_root = support.target(result, "file-root", "anything")
    assert support.observation(file_root, "directory")["state"] == "blocked", (
        "a child of a regular file is blocked, not absent"
    )

    linked_root = support.target(result, "linked-root", "complete")
    assert _group_root(result, "linked-root")["type"] == "symlink", (
        "the root must be observed as a symlink rather than followed"
    )
    assert support.observation(linked_root, "directory")["type"] == "directory", (
        "a symlinked root must be traversed to its real directory"
    )
    assert support.observation(linked_root, "marker")["type"] == "file", (
        "a marker beneath a symlinked root must be a regular file"
    )


def _group_root(result: dict[str, object], group_id: str) -> dict[str, object]:
    """Return the root observation recorded for the named group.

    Returns
    -------
    dict[str, object]
        The ``root`` observation of the first group with that identifier.
    """
    groups = typ.cast("list[dict[str, object]]", result["groups"])
    group = next(item for item in groups if item["id"] == group_id)
    return typ.cast("dict[str, object]", group["root"])


def _states(summary: dict[str, object], field: str) -> dict[str, int]:
    """Return one per-state count mapping from the summary."""
    return typ.cast("dict[str, int]", summary[field])


def test_mixed_tree_summarises_every_state(
    mixed_observation: tuple[dict[str, Path], dict[str, object]],
) -> None:
    """The summary counts every known state, including zero entries."""
    _tree, result = mixed_observation
    summary = typ.cast("dict[str, object]", result["summary"])
    assert summary["groups"] == 5, "the summary must count requested groups"
    assert summary["targets"] == 13, "the summary must count every target"
    assert summary["errors"] == 0, "the mixed tree has no observation errors"

    directories = _states(summary, "directory_states")
    assert directories["present"] == 10, "ten skill paths are present"
    assert directories["absent"] == 2, "two skill paths are absent"
    assert directories["blocked"] == 1, "one skill path is blocked by a file root"
    assert directories["error"] == 0, "no directory probe failed"
    assert directories["unobserved"] == 0, "a directory probe is never unobserved"

    markers = _states(summary, "marker_states")
    assert markers["present"] == 6, "six marker paths exist"
    assert markers["absent"] == 1, "one marker path is absent"
    assert markers["blocked"] == 0, "no marker path is blocked"
    assert markers["error"] == 0, "no marker probe failed"
    assert markers["unobserved"] == 6, "six markers are deliberately unprobed"

    roots = _states(summary, "root_states")
    assert roots["present"] == 4, "four roots exist"
    assert roots["absent"] == 1, "one root is absent"
    assert roots["blocked"] == 0, "no root path is blocked"
    assert roots["error"] == 0, "no root probe failed"
    assert roots["unobserved"] == 0, "a root probe is never unobserved"


def test_marker_is_classified_in_a_search_only_directory(tmp_path: Path) -> None:
    """A skill directory that grants search but not read still yields a marker.

    Anchoring the probe must not require read permission on the directory
    itself: a deployment that grants only search permission can still look up
    ``SKILL.md`` by name, so reporting an observation error there would be a
    false negative for a layout the previous ``stat`` loop handled.
    """
    root = tmp_path / "root"
    skill = root / "search-only"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("marker\n", encoding="utf-8")
    skill.chmod(0o111)
    try:
        result = module_test_utils.run_module(
            skill_layout_info,
            {"groups": [support.group(root, skills=["search-only"])]},
        )
    finally:
        skill.chmod(0o755)

    item = support.target(result, "group", "search-only")
    assert support.observation(item, "directory")["type"] == "directory", (
        "a search-only directory is still a directory"
    )
    marker = support.observation(item, "marker")
    assert (marker["state"], marker["type"]) == ("present", "file"), (
        "a marker must be classified without read permission on its directory"
    )
    assert result["complete"] is True, "the anchored probe must not report an error"


def test_root_tilde_is_expanded_and_dotdot_is_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Roots expand ``~`` but retain ``..`` exactly as the caller wrote it."""
    home = tmp_path / "home"
    (home / "skills" / "skill").mkdir(parents=True)
    (home / "skills" / "skill" / "SKILL.md").write_text("x", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))

    result = module_test_utils.run_module(
        skill_layout_info,
        {"groups": [{"id": "g", "root": "~/skills", "skills": ["skill"]}]},
    )

    expanded = str(home / "skills")
    groups = typ.cast("list[dict[str, object]]", result["groups"])
    observed_root = typ.cast("dict[str, object]", groups[0]["root"])
    assert observed_root["path"] == expanded, (
        "a tilde root must expand to the managed home directory"
    )

    dotted_root = str(home / "skills" / ".." / "skills")
    dotted = module_test_utils.run_module(
        skill_layout_info,
        {"groups": [{"id": "g", "root": dotted_root, "skills": ["skill"]}]},
    )
    item = typ.cast("list[dict[str, object]]", dotted["targets"])[0]
    assert item["root"] == dotted_root, "``..`` must not be collapsed"
    assert support.observation(item, "directory")["state"] == "present", (
        "a dotted root must still resolve to the real directory"
    )
