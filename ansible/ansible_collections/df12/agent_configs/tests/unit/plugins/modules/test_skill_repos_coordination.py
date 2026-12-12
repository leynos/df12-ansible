"""Exercise explicit shared-release coordination through every agent adapter."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from types import ModuleType

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import config_paths
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_pack_publish import (
    manage_skill_repository_packs,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_skill_repos,
    codex_cli_skill_repos,
    cursor_cli_skill_repos,
    deepseek_tui_skill_repos,
    factory_droid_skill_repos,
    goose_skill_repos,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    GitModule,
    commit,
    git,
    snapshot,
    upstream,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
)


@dataclasses.dataclass(frozen=True, slots=True)
class _Adapter:
    """Native user destination and default manifest owner for one entry point."""

    module: ModuleType
    native_root: str
    owner: str


_ADAPTERS = [
    pytest.param(
        _Adapter(codex_cli_skill_repos, ".agents/skills", "codex"), id="codex"
    ),
    pytest.param(
        _Adapter(claude_code_skill_repos, ".claude/skills", "claude"), id="claude"
    ),
    pytest.param(
        _Adapter(cursor_cli_skill_repos, ".cursor/skills", "cursor"), id="cursor"
    ),
    pytest.param(_Adapter(goose_skill_repos, ".agents/skills", "goose"), id="goose"),
    pytest.param(
        _Adapter(factory_droid_skill_repos, ".factory/skills", "factory_droid"),
        id="droid",
    ),
    pytest.param(
        _Adapter(deepseek_tui_skill_repos, ".deepseek/skills", "deepseek_tui"),
        id="deepseek",
    ),
]


@dataclasses.dataclass(frozen=True, slots=True)
class _SharedSelection:
    """Prepared co-owned release and cached successor at a native destination."""

    adapter: _Adapter
    destination: Path
    cache: Path
    url: str
    successor: str

    def options(self, version: str) -> dict[str, object]:
        """Select an immutable fixture release with cache reuse.

        Parameters
        ----------
        version
            Fixture tag identifying the desired complete pack.

        Returns
        -------
        dict[str, object]
            Public adapter arguments retaining the native user destination.
        """
        return {
            "repositories": [
                {"url": self.url, "version": version, "refresh": "missing"}
            ],
            "cache_dir": str(self.cache),
        }


def _prepare_shared_release(
    root: Path, patch: pytest.MonkeyPatch, adapter: _Adapter
) -> _SharedSelection:
    """Seed shared ownership and cache a changed tagged release without publishing it.

    Returns
    -------
    _SharedSelection
        Native v1 destination with both owners and immutable cached v2 objects.
    """
    original_expand = config_paths.expand_path

    def isolated_user_path(value: str) -> str:
        """Expand managed-user paths under the fixture's home directory.

        Returns
        -------
        str
            Isolated user path, or the normal expansion of an explicit path.
        """
        return (
            str(root / "home" / value[2:])
            if value.startswith("~/")
            else original_expand(value)
        )

    patch.setattr(config_paths, "expand_path", isolated_user_path)
    source = root / "source"
    url = upstream(source)
    git(source, "tag", "v1")
    selection = _SharedSelection(
        adapter, root / "home" / adapter.native_root, root / "cache", url, ""
    )
    run_module(adapter.module, {**selection.options("v1"), "owner": "peer"})
    run_module(adapter.module, selection.options("v1"))
    (source / "skills/demo/payload.bin").unlink()
    (source / "skills/demo/SKILL.md").write_text("Updated release\n", encoding="utf-8")
    successor = commit(source)
    git(source, "tag", "v2")
    run_module(adapter.module, {**selection.options("v2"), "path": str(root / "warm")})
    return dataclasses.replace(selection, successor=successor)


def _assert_installed_release(selection: _SharedSelection, version: str) -> None:
    """Verify complete pack contents and the provenance of both preserved owners."""
    entry = json.loads(
        (selection.destination / ".agent-skills-git.json").read_text(encoding="utf-8")
    )["packs"]["demo"]
    owners = sorted([selection.adapter.owner, "peer"])
    assert entry["owners"] == owners, (
        "coordination must preserve the native agent and peer owners"
    )
    for owner in owners:
        assert entry["selections"][owner]["source"] == selection.url, (
            "both owners must retain the selected repository"
        )
        assert entry["selections"][owner]["version"] == version, (
            "both owners must record the coordinated release"
        )
        if version == "v2":
            assert entry["selections"][owner]["commit"] == selection.successor, (
                "both owners must advance to the successor commit"
            )
    skill = selection.destination / "demo/SKILL.md"
    expected = "Updated release\n" if version == "v2" else "# Fixture\n"
    assert skill.read_text(encoding="utf-8") == expected, (
        "the installed pack must match its selected release"
    )
    assert (selection.destination / "demo/payload.bin").exists() is (version == "v1"), (
        "replacement must prune retired support files"
    )


@pytest.mark.parametrize("adapter", _ADAPTERS)
@pytest.mark.parametrize("check_mode", [False, True], ids=["apply", "check"])
def test_adapters_forward_explicit_peer_release_coordination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, adapter: _Adapter, check_mode: bool
) -> None:
    """Each adapter requires explicit peer intent before advancing a shared pin."""
    selection = _prepare_shared_release(tmp_path, monkeypatch, adapter)
    options = {**selection.options("v2"), "_ansible_check_mode": check_mode}
    before_destination = snapshot(selection.destination)
    before_cache = snapshot(selection.cache)
    assert_module_fails(adapter.module, options, "conflicts with owner peer")
    assert snapshot(selection.destination) == before_destination, (
        "a conflicting release must preserve the installed pack and ownership"
    )
    coordinated = {**options, "coordinated_owners": ["peer"]}
    result = run_module(adapter.module, coordinated)
    assert result["changed"] is True, (
        "explicit coordination should plan or apply the new release"
    )
    assert result["packs"][0]["state"] == "updated", (
        "the cached successor should replace the complete pack"
    )
    assert snapshot(selection.cache) == before_cache, (
        "immutable cached releases should require no cache writes"
    )
    if check_mode:
        assert snapshot(selection.destination) == before_destination, (
            "check mode must not publish contents or owner provenance"
        )
        _assert_installed_release(selection, "v1")
    else:
        _assert_installed_release(selection, "v2")
        assert run_module(adapter.module, coordinated)["changed"] is False, (
            "the coordinated agent's second convergence must be unchanged"
        )
        peer_options = {**selection.options("v2"), "owner": "peer"}
        assert run_module(adapter.module, peer_options)["changed"] is False, (
            "the peer's successor selection must already be converged"
        )


@pytest.mark.parametrize("owners", [[""], ["  "], [None], [1], [{}], ["peer", ""]])
@pytest.mark.parametrize("check_mode", [False, True], ids=["apply", "check"])
def test_invalid_peer_identifiers_fail_before_git_or_publication(
    tmp_path: Path, owners: list[object], check_mode: bool
) -> None:
    """Invalid raw peer lists are rejected before Git resolution or filesystem writes."""
    module = GitModule(check_mode=check_mode)
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match="coordinated_owners"):
        manage_skill_repository_packs(
            module,
            str(tmp_path / "skills"),
            "codex",
            repositories=["file:///unread-fixture"],
            cache_dir=str(tmp_path / "cache"),
            coordinated_owners=owners,
        )
    assert not module.commands, (
        "invalid owner identifiers must fail before any Git command"
    )
    assert snapshot(tmp_path) == before, (
        "validation failure must not create cache or destination files"
    )
