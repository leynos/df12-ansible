"""Verify byte-exact Git skill publication and manifest ownership."""

import os
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_pack_publish import (
    manage_skill_repository_packs,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    GitModule,
    commit,
    upstream,
)


@pytest.mark.parametrize("layout", ["skills", "skill"])
def test_complete_pack_and_unchanged_convergence(tmp_path: Path, layout: str) -> None:
    """Both root spellings preserve support bytes and converge unchanged."""
    url = upstream(tmp_path / "upstream", root=layout)
    module = GitModule()
    options = {"repositories": [url], "cache_dir": str(tmp_path / "cache")}
    destination = str(tmp_path / "installed")
    first = manage_skill_repository_packs(module, destination, "codex", **options)
    assert first["changed"] is True, "The initial publication should report a change."
    assert (
        tmp_path / "installed/demo/payload.bin"
    ).read_bytes() == b"\x00\xff\x80\n", (
        "The published support file should retain its binary bytes."
    )
    assert (tmp_path / "installed/demo/scripts/run").stat().st_mode & 0o777 == 0o755, (
        "Executable support files should retain mode 0755."
    )
    second = manage_skill_repository_packs(module, destination, "codex", **options)
    assert second["changed"] is False, (
        "A second unchanged convergence should report no change."
    )


def test_source_updates_prune_retired_support_files(tmp_path: Path) -> None:
    """A source update removes stale files inside a managed pack (#212)."""
    source = tmp_path / "upstream"
    url = upstream(source)
    module = GitModule()
    options = {"repositories": [url], "cache_dir": str(tmp_path / "cache")}
    root = tmp_path / "installed"
    manage_skill_repository_packs(module, str(root), "codex", **options)
    (source / "skills/demo/payload.bin").unlink()
    (source / "skills/demo/SKILL.md").write_text("Updated\n", encoding="utf-8")
    commit(source)
    result = manage_skill_repository_packs(module, str(root), "codex", **options)
    assert result["changed"] is True, "Updating the source pack should report a change."
    assert not (root / "demo/payload.bin").exists(), (
        "A retired support file should be pruned from the managed pack."
    )
    assert (root / "demo/SKILL.md").read_text() == "Updated\n", (
        "The installed skill document should match the updated source."
    )


@pytest.mark.parametrize("check_mode", [False, True])
def test_shared_owners_release_only_after_last_owner(
    tmp_path: Path, check_mode: bool
) -> None:
    """Codex and goose share a pack and remove it only after both release it."""
    import json

    url = upstream(tmp_path / "source")
    root = tmp_path / "installed"
    module = GitModule()
    options = {
        "repositories": [url],
        "cache_dir": str(tmp_path / "cache"),
        "cache_max_age": 300,
    }
    manage_skill_repository_packs(module, str(root), "codex", **options)
    manage_skill_repository_packs(module, str(root), "goose", **options)
    manifest = root / ".agent-skills-git.json"
    assert json.loads(manifest.read_text())["packs"]["demo"]["owners"] == [
        "codex",
        "goose",
    ], "The manifest should record both Codex and goose as owners."
    module.check_mode = check_mode
    result = manage_skill_repository_packs(
        module, str(root), "codex", state="absent", **options
    )
    assert result["removed"] == [], "Releasing one of two owners should remove no pack."
    assert (root / "demo").exists(), (
        "The shared pack should remain while goose still owns it."
    )
    if check_mode:
        assert json.loads(manifest.read_text())["packs"]["demo"]["owners"] == [
            "codex",
            "goose",
        ], "Check mode should leave both owners in the manifest."
    else:
        result = manage_skill_repository_packs(
            module, str(root), "goose", state="absent", **options
        )
        assert result["removed"] == ["demo"], (
            "The final owner release should report the removed pack."
        )
        assert not (root / "demo").exists(), (
            "The pack should be removed after its final owner releases it."
        )


@pytest.mark.parametrize("policy", ["fail", "adopt"])
@pytest.mark.parametrize("check_mode", [False, True])
def test_operator_collision_and_unrelated_skills(
    tmp_path: Path, policy: str, check_mode: bool
) -> None:
    """Adoption is explicit and unrelated operator-owned directories survive."""
    url = upstream(tmp_path / "source")
    root = tmp_path / "installed"
    (root / "demo").mkdir(parents=True)
    (root / "demo/old").write_text("operator", encoding="utf-8")
    (root / "unrelated").mkdir()
    (root / "unrelated/SKILL.md").write_text("keep", encoding="utf-8")
    module = GitModule()
    options = {
        "repositories": [url],
        "cache_dir": str(tmp_path / "cache"),
        "conflict": policy,
    }
    # Warm the shared objects so check mode can validate the complete tree.
    manage_skill_repository_packs(module, str(tmp_path / "warm"), "warm", **options)
    module.check_mode = check_mode
    if policy == "fail":
        with pytest.raises(ValueError, match="Unmanaged"):
            manage_skill_repository_packs(module, str(root), "codex", **options)
    else:
        result = manage_skill_repository_packs(module, str(root), "codex", **options)
        assert result["changed"] is True, (
            "Adopting the existing pack should report a change."
        )
        assert (root / "demo/old").exists() == check_mode, (
            "Check mode should preserve operator files until adoption runs."
        )
    assert (root / "unrelated/SKILL.md").read_text() == "keep", (
        "Adoption should leave the unrelated operator skill untouched."
    )


def test_multiple_sources_and_duplicate_pack_names(tmp_path: Path) -> None:
    """Different sources install together; ambiguous names report both URLs."""
    urls = [
        upstream(tmp_path / "a", name="one"),
        upstream(tmp_path / "b", root="skill", name="two"),
    ]
    module = GitModule()
    root = tmp_path / "installed"
    options = {"repositories": urls, "cache_dir": str(tmp_path / "cache")}
    result = manage_skill_repository_packs(module, str(root), "codex", **options)
    assert {pack["name"] for pack in result["packs"]} == {"one", "two"}, (
        "Both distinct source packs should be installed."
    )
    (tmp_path / "b/skill/two").rename(tmp_path / "b/skill/one")
    commit(tmp_path / "b")
    with pytest.raises(ValueError, match="Duplicate") as error:
        manage_skill_repository_packs(module, str(root), "codex", **options)
    assert all(url in str(error.value) for url in urls), (
        "Duplicate-name diagnostics should identify both source URLs."
    )
    assert (root / "two").exists(), (
        "A duplicate-name failure should preserve the previously installed pack."
    )


@pytest.mark.parametrize(
    "link_target", ["scripts/run", "./scripts/run", "scripts//run"]
)
@pytest.mark.parametrize("check_mode", [False, True])
def test_drift_and_safe_symlinks_are_converged(
    tmp_path: Path, link_target: str, check_mode: bool
) -> None:
    """Edited, extra, missing, and chmod-drift files trigger complete replacement."""
    source = tmp_path / "source"
    url = upstream(source)
    (source / "skills/demo/link").symlink_to(link_target)
    commit(source)
    module = GitModule()
    root = tmp_path / "installed"
    options = {"repositories": [url], "cache_dir": str(tmp_path / "cache")}
    manage_skill_repository_packs(module, str(root), "codex", **options)
    (root / "demo/extra").write_text("stale", encoding="utf-8")
    (root / "demo/SKILL.md").write_text("edited", encoding="utf-8")
    (root / "demo/payload.bin").unlink()
    (root / "demo/scripts/run").chmod(0o644)
    result = manage_skill_repository_packs(module, str(root), "codex", **options)
    assert result["packs"][0]["state"] == "updated", (
        "Edited pack content should be classified as updated."
    )
    assert not (root / "demo/extra").exists(), (
        "Replacement should prune an extra operator edit inside the managed pack."
    )
    assert (root / "demo/link").is_symlink(), (
        "A safe internal symlink should remain a symlink."
    )
    assert (root / "demo/link").read_bytes().startswith(b"#!/bin/sh"), (
        "The preserved symlink should resolve to the executable content."
    )
    # Assert raw bytes' spelling: Path.readlink would hide the regression (#250).
    # site issue 250
    # ruff: ignore[os-readlink]
    assert os.readlink(root / "demo/link") == link_target, (
        "Publication should preserve the exact upstream symlink target."
    )
    module.check_mode = check_mode
    assert (
        manage_skill_repository_packs(module, str(root), "codex", **options)["changed"]
        is False
    ), "A second convergence after drift repair should be unchanged."


def test_different_owner_selections_conflict(tmp_path: Path) -> None:
    """A co-owner cannot replace content managed from a different repository."""
    first = upstream(tmp_path / "a")
    second = upstream(tmp_path / "b")
    (tmp_path / "b/skills/demo/SKILL.md").write_text("different", encoding="utf-8")
    commit(tmp_path / "b")
    module = GitModule()
    root = str(tmp_path / "installed")
    cache = str(tmp_path / "cache")
    manage_skill_repository_packs(
        module, root, "codex", repositories=[first], cache_dir=cache
    )
    with pytest.raises(ValueError, match="conflicts"):
        manage_skill_repository_packs(
            module, root, "goose", repositories=[second], cache_dir=cache
        )


def test_shared_source_refresh_preserves_coowners(tmp_path: Path) -> None:
    """A moving shared URL/ref updates both readers without dropping ownership."""
    import json

    url = upstream(tmp_path / "source")
    module = GitModule()
    root = str(tmp_path / "installed")
    options = {"repositories": [url], "cache_dir": str(tmp_path / "cache")}
    for owner in ("codex", "goose"):
        manage_skill_repository_packs(module, root, owner, **options)
    (tmp_path / "source/skills/demo/SKILL.md").write_text("updated", encoding="utf-8")
    commit(tmp_path / "source")
    manage_skill_repository_packs(module, root, "codex", **options)
    owners = json.loads((Path(root) / ".agent-skills-git.json").read_text())["packs"][
        "demo"
    ]["owners"]
    assert owners == ["codex", "goose"], (
        "Refreshing shared content should preserve both owners."
    )
    assert (
        manage_skill_repository_packs(module, root, "goose", **options)["changed"]
        is False
    ), "The second owner should observe the refreshed pack without more changes."


def test_check_mode_never_writes_cold_or_stale_cache(tmp_path: Path) -> None:
    """Uncached check mode reports pending discovery and stale refs without writes."""
    url = upstream(tmp_path / "source")
    root = str(tmp_path / "installed")
    cache = tmp_path / "cache"
    options = {"repositories": [url], "cache_dir": str(cache)}
    cold = manage_skill_repository_packs(
        GitModule(check_mode=True), root, "codex", **options
    )
    assert cold["repositories"][0]["cache_state"] == "missing", (
        "Cold check mode should report that the repository cache is missing."
    )
    assert cold["packs"][0]["state"] == "pending", (
        "Without cached tree data, the pack should be reported as pending."
    )
    assert not cache.exists() and not Path(root).exists(), (
        "Cold check mode should create neither cache nor destination."
    )
    manage_skill_repository_packs(GitModule(), root, "codex", **options)
    (tmp_path / "source/skills/demo/SKILL.md").write_text("new", encoding="utf-8")
    commit(tmp_path / "source")
    before = {
        str(path.relative_to(tmp_path)): path.read_bytes()
        for path in cache.rglob("*")
        if path.is_file()
    }
    stale = manage_skill_repository_packs(
        GitModule(check_mode=True), root, "codex", **options
    )
    after = {
        str(path.relative_to(tmp_path)): path.read_bytes()
        for path in cache.rglob("*")
        if path.is_file()
    }
    assert before == after, "Stale check mode should leave every cached file unchanged."
    assert stale["repositories"][0]["cache_state"] == "stale", (
        "A ref older than the refresh policy should be reported as stale."
    )
    assert (Path(root) / "demo/SKILL.md").read_text() == "# Fixture\n", (
        "Stale check mode should leave the installed pack unchanged."
    )


def test_cached_check_mode_plans_exact_drift_without_writes(tmp_path: Path) -> None:
    """Readable cached content gives an exact unchanged or drift plan in check mode."""
    url = upstream(tmp_path / "source")
    module = GitModule()
    root = str(tmp_path / "installed")
    options = {"repositories": [url], "cache_dir": str(tmp_path / "cache")}
    manage_skill_repository_packs(module, root, "codex", **options)
    module.check_mode = True
    assert (
        manage_skill_repository_packs(module, root, "codex", **options)["changed"]
        is False
    ), "An unchanged cached destination should plan no changes."
    (Path(root) / "demo/SKILL.md").write_text("edited", encoding="utf-8")
    assert (
        manage_skill_repository_packs(module, root, "codex", **options)["packs"][0][
            "state"
        ]
        == "updated"
    ), "Check mode should classify edited managed content as updated."
    assert (Path(root) / "demo/SKILL.md").read_text() == "edited", (
        "Check mode should leave the operator-edited file untouched."
    )


def test_shared_locks_coordinate_simultaneous_agents(tmp_path: Path) -> None:
    """Concurrent cache and destination writers retain both owner sets."""
    import concurrent.futures
    import json

    url = upstream(tmp_path / "source")
    root = str(tmp_path / "installed")
    modules = [GitModule(), GitModule()]

    def install(index: int) -> dict:
        """Converge one independent owner through the real lock implementation."""
        return manage_skill_repository_packs(
            modules[index],
            root,
            ("codex", "goose")[index],
            repositories=[url],
            cache_dir=str(tmp_path / "cache"),
            cache_max_age=300,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(install, [0, 1]))
    assert all(result["changed"] for result in results), (
        "Both concurrent owners should report their ownership change."
    )
    assert (
        sum("fetch" in command for module in modules for command in module.commands)
        == 1
    ), "Concurrent owners should share one repository fetch."
    owners = json.loads((Path(root) / ".agent-skills-git.json").read_text())["packs"][
        "demo"
    ]["owners"]
    assert owners == ["codex", "goose"], (
        "The concurrent manifest should retain both owner records."
    )


def test_identical_sources_coown_without_provenance_oscillation(tmp_path: Path) -> None:
    """Distinct sources with identical bytes share ownership and stay idempotent."""
    first = upstream(tmp_path / "a")
    second = upstream(tmp_path / "b")
    module = GitModule()
    root = str(tmp_path / "installed")
    cache = str(tmp_path / "cache")
    manage_skill_repository_packs(
        module, root, "codex", repositories=[first], cache_dir=cache
    )
    manage_skill_repository_packs(
        module, root, "goose", repositories=[second], cache_dir=cache
    )
    assert not manage_skill_repository_packs(
        module, root, "codex", repositories=[first], cache_dir=cache
    )["changed"], (
        "Repeated Codex convergence should not change identical source ownership."
    )
    assert not manage_skill_repository_packs(
        module, root, "goose", repositories=[second], cache_dir=cache
    )["changed"], (
        "Repeated goose convergence should not change identical source ownership."
    )
    (tmp_path / "a/skills/demo/SKILL.md").write_text("changed", encoding="utf-8")
    commit(tmp_path / "a")
    with pytest.raises(ValueError, match="conflicts"):
        manage_skill_repository_packs(
            module, root, "codex", repositories=[first], cache_dir=cache
        )
