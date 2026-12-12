"""Preserve independent pins while explicitly coordinating a shared-root release."""

import json
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_pack_publish import (
    manage_skill_repository_packs,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_cache import (
    resolve_repository,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_sources import (
    normalize_repositories,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    GitModule,
    commit,
    git,
    snapshot,
    upstream,
)


def _assert_published_shared_release(root: Path, second_commit: str) -> None:
    """Check replacement contents and synchronized provenance for the shared pin."""
    entry = json.loads((root / ".agent-skills-git.json").read_text())["packs"][
        "agent-browser"
    ]
    assert entry["owners"] == ["codex", "goose"], (
        "A release update must retain both owners"
    )
    assert all(
        selection["version"] == "v2" and selection["commit"] == second_commit
        for selection in entry["selections"].values()
    ), "Peer intent must synchronize provenance to the new release"
    assert not (root / "agent-browser/payload.bin").exists(), (
        "Release replacement must prune retired support files"
    )
    assert (root / "agent-browser/SKILL.md").read_text() == "# Release two\n", (
        "The new release must publish complete pack contents"
    )


@pytest.mark.parametrize("owner", ["codex", "goose"])
@pytest.mark.parametrize("check_mode", [False, True])
def test_shared_release_update_requires_explicit_peer_intent(
    tmp_path: Path, owner: str, check_mode: bool
) -> None:
    """A shared tag update needs consent, prunes stale files, and then converges."""
    source = tmp_path / "source"
    url = upstream(source, name="agent-browser")
    first_commit = git(source, "rev-parse", "HEAD")
    git(source, "tag", "v1")
    cache = tmp_path / "cache"
    root = tmp_path / "skills"
    module = GitModule()
    old = {"url": url, "version": "v1", "refresh": "missing"}
    options = {"repositories": [old], "cache_dir": str(cache), "cache_max_age": 300}
    for peer in ["codex", "goose"]:
        manage_skill_repository_packs(module, str(root), peer, **options)
    (source / "skills/agent-browser/SKILL.md").write_text(
        "# Release two\n", encoding="utf-8"
    )
    (source / "skills/agent-browser/payload.bin").unlink()
    second_commit = commit(source)
    git(source, "tag", "v2")
    new = {"url": url, "version": "v2", "refresh": "missing"}
    resolve_repository(module, normalize_repositories([new])[0], cache, 300)
    options["repositories"] = [new]
    before_root = snapshot(root)
    before_cache = snapshot(cache)
    module.check_mode = check_mode
    with pytest.raises(ValueError, match="conflicts with owner"):
        manage_skill_repository_packs(module, str(root), owner, **options)
    assert snapshot(root) == before_root, (
        "Independent pins must preserve the shared pack"
    )
    result = manage_skill_repository_packs(
        module, str(root), owner, coordinated_owners=["codex", "goose"], **options
    )
    assert result["changed"] is True, "The coordinated release must plan a pack update"
    assert result["packs"][0]["state"] == "updated", (
        "A release change must replace the managed pack"
    )
    if check_mode:
        assert snapshot(root) == before_root, (
            "Check mode must preserve the published release"
        )
        assert snapshot(cache) == before_cache, (
            "Check mode must preserve both cached refs"
        )
        module.check_mode = False
        manage_skill_repository_packs(
            module, str(root), owner, coordinated_owners=["codex", "goose"], **options
        )
    _assert_published_shared_release(root, second_commit)
    previous = resolve_repository(module, normalize_repositories([old])[0], cache, 300)
    assert previous.commit == first_commit and not previous.fetched, (
        "The previous required release ref must remain reusable"
    )
    for peer in ["codex", "goose"]:
        repeat = manage_skill_repository_packs(module, str(root), peer, **options)
        assert repeat["changed"] is False, (
            "Both agents must converge unchanged after the coordinated update"
        )
