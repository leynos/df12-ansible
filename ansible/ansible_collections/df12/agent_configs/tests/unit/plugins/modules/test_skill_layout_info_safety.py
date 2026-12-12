"""Observation-error and immutability tests for the skill layout module.

A failed probe must report an error rather than a false absence, and neither a
successful nor a rejected request may alter paths, links, metadata, or file
bytes in normal or check mode.
"""

from __future__ import annotations

import errno
import os
import shutil
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import skill_layout_info
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    skill_layout_read_guard as guard,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    skill_layout_test_support as support,
)


@pytest.mark.parametrize(
    ("error", "errno_name"),
    [
        (PermissionError(errno.EACCES, "denied"), "EACCES"),
        (OSError(errno.EIO, "input/output error"), "EIO"),
    ],
    ids=["permission", "eio"],
)
def test_observation_errors_are_not_reported_as_absent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: OSError,
    errno_name: str,
) -> None:
    """An ``lstat`` failure reports ``error`` with its errno, never ``absent``."""
    skill = tmp_path / "root" / "broken"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("x", encoding="utf-8")
    real_lstat = Path.lstat

    def fake_lstat(path: Path) -> os.stat_result:
        """Fail only for the probed skill directory, delegating otherwise."""
        if path == skill:
            raise error
        return real_lstat(path)

    monkeypatch.setattr(Path, "lstat", fake_lstat)

    result = module_test_utils.run_module(
        skill_layout_info,
        {"groups": [support.group(tmp_path / "root", skills=["broken"])]},
    )

    item = support.target(result, "group", "broken")
    directory = support.observation(item, "directory")
    assert directory["state"] == "error", "a failed probe must not be absent"
    assert directory["errno"] == errno_name, "the symbolic errno must be reported"
    assert directory["message"], "an error observation must retain its diagnostic"
    marker = support.observation(item, "marker")
    assert marker["state"] == "unobserved", "the marker must not be probed"
    assert marker["reason"] is not None, "the marker skip must be explained"
    assert result["complete"] is False, "an observation error must be incomplete"
    summary = typ.cast("dict[str, object]", result["summary"])
    assert summary["errors"] == 1, "the summary must count the failed probe"


@pytest.mark.skipif(
    os.geteuid() == 0,
    reason="permission denial is ineffective when the test runs as root",
)
def test_unreadable_parent_is_a_real_permission_error(tmp_path: Path) -> None:
    """A real ``EACCES`` from an unreadable root parent is reported as error."""
    root = tmp_path / "root"
    skill = root / "blocked"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("x", encoding="utf-8")
    root.chmod(0o000)
    try:
        result = module_test_utils.run_module(
            skill_layout_info,
            {"groups": [{"id": "g", "root": str(root), "skills": ["blocked"]}]},
        )
    finally:
        root.chmod(0o755)

    directory = support.observation(support.target(result, "g", "blocked"), "directory")
    assert directory["state"] == "error", "a real denial must be an error"
    assert directory["errno"] == "EACCES", "the real denial must report EACCES"
    assert result["complete"] is False, "a real denial must be incomplete"


def test_marker_probe_is_anchored_to_the_observed_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A skill directory swapped for a symlink cannot redirect the marker probe.

    The directory probe and the marker probe are separate system calls, so a
    concurrent replacement could otherwise make the marker probe resolve
    another tree's ``SKILL.md``. The probe must refuse the swapped link rather
    than report the decoy marker as the installed skill.
    """
    root = tmp_path / "root"
    skill = root / "swapped"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("real\n", encoding="utf-8")
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    (decoy / "SKILL.md").write_text("decoy\n", encoding="utf-8")
    real_lstat = Path.lstat
    swapped = False

    def swapping_lstat(path: Path) -> os.stat_result:
        """Report the real directory, then replace it with a decoy symlink."""
        nonlocal swapped
        metadata = real_lstat(path)
        if path == skill and not swapped:
            swapped = True
            shutil.rmtree(skill)
            skill.symlink_to(decoy, target_is_directory=True)
        return metadata

    monkeypatch.setattr(Path, "lstat", swapping_lstat)

    result = module_test_utils.run_module(
        skill_layout_info,
        {"groups": [support.group(root, skills=["swapped"])]},
    )

    assert swapped, "the test must exercise the swap between the two probes"
    item = support.target(result, "group", "swapped")
    directory = support.observation(item, "directory")
    assert directory["type"] == "directory", (
        "the directory probe must report the real directory it observed"
    )
    marker = support.observation(item, "marker")
    assert marker["state"] == "error", (
        "an anchored probe must report the swapped directory, not follow it"
    )
    assert marker["errno"], "the anchored open must report why it refused the path"
    assert str(skill) in marker["message"], (
        "the diagnostic must name the directory that could not be anchored"
    )
    assert marker["type"] is None, "the decoy marker must not be observed"
    assert result["complete"] is False, "a refused marker probe must be incomplete"


@pytest.mark.parametrize("check_mode", [False, True], ids=["normal", "check"])
def test_observation_leaves_the_tree_unchanged(
    tmp_path: Path, check_mode: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A valid request reads no marker bytes and alters nothing."""
    tree = support.build_tree(tmp_path)
    before = support.snapshot(tmp_path)
    args: dict[str, object] = {"groups": support.mixed_groups(tree)}
    if check_mode:
        args["_ansible_check_mode"] = True
    # The request observes the same markers through the linked root too, so a
    # read via that path must trip the guard just as a read via the real one.
    marker_roots = [tree["root"], tree["linked_root"]]
    markers = [
        root / name / "SKILL.md"
        for root in marker_roots
        for name in support.SKILL_NAMES
    ]

    with monkeypatch.context() as marker_guard:
        attempts = guard.refuse_marker_reads(marker_guard, markers)
        result = module_test_utils.run_module(skill_layout_info, args)

    assert result["changed"] is False, "observation must never report a change"
    assert not attempts, "observation must classify markers without reading them"
    present = support.observation(support.target(result, "main", "complete"), "marker")
    assert present["state"] == "present", "the guard must cover a real marker probe"
    assert support.snapshot(tmp_path) == before, (
        "observing the layout must not alter the filesystem"
    )


@pytest.mark.parametrize("check_mode", [False, True], ids=["normal", "check"])
def test_malformed_request_leaves_the_tree_unchanged(
    tmp_path: Path, check_mode: bool
) -> None:
    """A rejected request changes no path, link, metadata, or file byte."""
    tree = support.build_tree(tmp_path)
    before = support.snapshot(tmp_path)
    args: dict[str, object] = {
        "groups": [{"id": "g", "root": str(tree["root"]), "skills": ["ok", "bad/x"]}]
    }
    if check_mode:
        args["_ansible_check_mode"] = True

    module_test_utils.set_module_args(args)
    with pytest.raises(module_test_utils.AnsibleFailJsonError):
        skill_layout_info.main()

    assert support.snapshot(tmp_path) == before, (
        "a rejected request must not alter the filesystem"
    )
