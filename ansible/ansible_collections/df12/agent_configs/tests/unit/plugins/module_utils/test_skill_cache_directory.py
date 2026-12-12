"""Preserve operator directory permissions while enforcing private Git caches."""

import os
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_cache_directory,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_cache import (
    prepare_cache_directory,
    resolve_repository,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_sources import (
    normalize_repositories,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    GitModule,
    snapshot,
    upstream,
)


@pytest.mark.parametrize("kind", ["cache", "locks"])
@pytest.mark.parametrize("mode", [0o755, 0o775])
@pytest.mark.parametrize("check_mode", [False, True])
def test_existing_shared_directory_is_rejected_without_changes(
    tmp_path: Path, kind: str, mode: int, check_mode: bool
) -> None:
    """An unsafe existing cache or lock directory must retain all operator state."""
    root = tmp_path / "cache"
    root.mkdir(mode=0o700)
    directory = root
    if kind == "locks":
        directory = root / "locks"
        directory.mkdir(mode=0o700)
    directory.chmod(mode)
    (directory / "operator-file").write_bytes(b"Preserve operator contents\n")
    before = snapshot(root)
    with pytest.raises(ValueError, match=r"private.*0700.*owned"):
        prepare_cache_directory(root, check_mode=check_mode)
    assert snapshot(root) == before, (
        "Rejection must preserve existing modes, timestamps, files and directories."
    )


@pytest.mark.parametrize("check_mode", [False, True])
def test_missing_directories_respect_check_mode(
    tmp_path: Path, check_mode: bool
) -> None:
    """New cache and lock directories are private, while check mode writes nothing."""
    root = tmp_path / "parent" / "cache"
    prepare_cache_directory(root, check_mode=check_mode)
    if check_mode:
        assert not root.parent.exists(), "Check mode must not create cache ancestors."
    else:
        for directory in (root, root / "locks"):
            assert directory.stat().st_mode & 0o7777 == 0o700, (
                "Only new managed directories should receive exact private modes."
            )


@pytest.mark.parametrize("check_mode", [False, True])
def test_existing_private_directories_are_not_chmodded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check_mode: bool
) -> None:
    """Valid operator-owned directories require no permission writes on repeat runs."""
    root = tmp_path / "cache"
    prepare_cache_directory(root)
    before = snapshot(root)

    def reject_chmod(_path: Path, _mode: int) -> None:
        """Expose an unexpected permission write to an existing directory."""
        pytest.fail("An existing private directory must not be chmodded")

    monkeypatch.setattr(Path, "chmod", reject_chmod)
    prepare_cache_directory(root, check_mode=check_mode)
    assert snapshot(root) == before, "Reusing private directories must retain state."


@pytest.mark.parametrize("check_mode", [False, True])
def test_foreign_ownership_is_rejected_without_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check_mode: bool
) -> None:
    """Private mode alone does not authorize use of another managed user's cache."""
    root = tmp_path / "cache"
    prepare_cache_directory(root)
    before = snapshot(root)
    other_uid = root.stat().st_uid + 1
    monkeypatch.setattr(skill_cache_directory.os, "geteuid", lambda: other_uid)
    with pytest.raises(ValueError, match="owned by the managed user"):
        prepare_cache_directory(root, check_mode=check_mode)
    assert snapshot(root) == before, "Owner validation must not change operator state."


@pytest.mark.parametrize("kind", ["cache", "locks"])
@pytest.mark.parametrize("check_mode", [False, True])
def test_directory_symlinks_are_rejected_without_changes(
    tmp_path: Path, kind: str, check_mode: bool
) -> None:
    """Cache and lock symlinks must retain their links and untouched external targets."""
    root = tmp_path / "cache"
    target = tmp_path / "operator"
    target.mkdir(mode=0o700)
    (target / "keep").write_bytes(b"Operator content\n")
    directory = root
    if kind == "locks":
        root.mkdir(mode=0o700)
        directory = root / "locks"
    directory.symlink_to(target, target_is_directory=True)
    before = snapshot(target)
    with pytest.raises(ValueError, match="must not be symlinks"):
        prepare_cache_directory(root, check_mode=check_mode)
    assert directory.is_symlink() and snapshot(target) == before, (
        "Rejecting a link must preserve the link and its target."
    )


@pytest.mark.parametrize("check_mode", [False, True])
def test_repository_resolution_validates_existing_directory_permissions(
    tmp_path: Path, check_mode: bool
) -> None:
    """Both real repository modes reject a cache whose permissions became unsafe."""
    spec = normalize_repositories([upstream(tmp_path / "source")])[0]
    root = tmp_path / "cache"
    resolve_repository(GitModule(), spec, root, 300)
    root.chmod(0o755)
    before = snapshot(root)
    with pytest.raises(ValueError, match=r"private.*0700.*owned"):
        resolve_repository(GitModule(check_mode=check_mode), spec, root, 300)
    assert snapshot(root) == before, (
        "Failed normal and check-mode resolution must preserve cache contents."
    )


@pytest.mark.parametrize("kind", ["cache", "locks"])
@pytest.mark.parametrize("check_mode", [False, True])
def test_regular_files_cannot_be_cache_directories(
    tmp_path: Path, kind: str, check_mode: bool
) -> None:
    """Invalid file paths must fail without replacing operator-owned file contents."""
    root = tmp_path / "cache"
    directory = root
    if kind == "locks":
        root.mkdir(mode=0o700)
        directory = root / "locks"
    directory.write_bytes(b"Preserve this file\n")
    before = snapshot(root)
    with pytest.raises(ValueError, match=r"private.*0700.*owned"):
        prepare_cache_directory(root, check_mode=check_mode)
    assert snapshot(root) == before, "Directory validation must preserve file state."


def test_new_directories_receive_private_mode_with_restrictive_umask(
    tmp_path: Path,
) -> None:
    """Only newly created directories may override the process umask for private access."""
    root = tmp_path / "cache"
    previous_umask = os.umask(0o777)
    try:
        prepare_cache_directory(root)
    finally:
        os.umask(previous_umask)
    for directory in (root, root / "locks"):
        assert directory.stat().st_mode & 0o7777 == 0o700, (
            "New private directories must remain usable under restrictive umasks."
        )
