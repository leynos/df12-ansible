"""Exercise every agent repository adapter through real Ansible and local Git."""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

import pytest
import yaml
from ansible_collections.df12.agent_configs.plugins.doc_fragments.skill_repos import (
    ModuleDocFragment,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_paths,
    skill_repository_module,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    codex_cli_skill_repos,
    goose_skill_repos,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    commit,
    upstream,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    snapshot as filesystem_snapshot,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.test_skill_repo_adapter_fixtures import (
    AGENT_CASES,
    DESTINATION_CASES,
    AgentCase,
)

if typ.TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion


@pytest.mark.parametrize("agent_case", AGENT_CASES)
def test_repository_documentation_matches_arguments(agent_case: AgentCase) -> None:
    """Shared documentation preserves every option and each native agent default."""
    local = yaml.safe_load(agent_case.module.DOCUMENTATION)
    common = yaml.safe_load(ModuleDocFragment.DOCUMENTATION)
    assert local["extends_documentation_fragment"] == [
        "df12.agent_configs.skill_repos"
    ], "Each adapter should load the same repository-pack documentation fragment."
    assert set(local["options"]) == {"owner"}, (
        "Only the agent-specific owner default should remain in local options."
    )
    documented = common["options"] | local["options"]
    arguments = skill_repository_module.argument_spec(agent_case.owner)
    assert set(documented) == set(arguments), (
        "The expanded documentation should describe every supported option."
    )
    for name, specification in arguments.items():
        for field in ("type", "elements", "required", "choices", "default"):
            if field in specification:
                assert documented[name].get(field) == specification[field], (
                    f"Documented {name}.{field} should match the runtime argument."
                )
    native_description = " ".join(local["description"])
    assert f"C(~/{agent_case.user_root})" in native_description, (
        "The native user directory should remain documented by its adapter."
    )
    assert f"C({agent_case.project_root})" in native_description, (
        "The native project directory should remain documented by its adapter."
    )


def _assert_complete_native_packs(destination: Path, agent_case: AgentCase) -> None:
    """Check complete support-file publication and ownership at a native root."""
    manifest = json.loads(
        (destination / ".agent-skills-git.json").read_text(encoding="utf-8")
    )
    for name in ["first", "second"]:
        assert (destination / name / "payload.bin").read_bytes() == b"\x00\xff\x80\n", (
            "Each native skill pack should retain the complete binary support file."
        )
        script = destination / name / "scripts/run"
        assert script.read_bytes() == b"#!/bin/sh\nexit 0\n", (
            "Each native skill pack should retain the executable script bytes."
        )
        assert script.stat().st_mode & 0o777 == 0o755, (
            "Executable support files should be installed with mode 0755."
        )
        assert manifest["packs"][name]["owners"] == [agent_case.owner], (
            "The manifest should assign each installed pack to this agent."
        )


@pytest.mark.parametrize("agent_case", AGENT_CASES)
@pytest.mark.parametrize("destination_case", DESTINATION_CASES)
def test_native_paths_complete_packs_and_cached_convergence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    agent_case: AgentCase,
    destination_case: tuple[str, str],
) -> None:
    """All adapters preserve two complete packs and converge unchanged at native roots."""
    scope, layout = destination_case
    expand_path = config_paths.expand_path

    def fixture_path(value: str) -> str:
        """Isolate user-path expansion without changing the process home."""
        return (
            str(tmp_path / "home" / value[2:])
            if value.startswith("~/")
            else expand_path(value)
        )

    monkeypatch.setattr(config_paths, "expand_path", fixture_path)
    first = upstream(tmp_path / "first", layout, "first")
    second = upstream(
        tmp_path / "second", "skill" if layout == "skills" else "skills", "second"
    )
    options = {
        "repositories": [
            first,
            {"url": second, "version": "main", "refresh": "missing"},
        ],
        "cache_dir": str(tmp_path / "cache"),
        "cache_max_age": 300,
    }
    match scope:
        case "user":
            destination = tmp_path / "home" / agent_case.user_root
        case "project":
            options.update(scope="project", project_dir=str(tmp_path / "project"))
            destination = tmp_path / "project" / agent_case.project_root
        case _:
            destination = tmp_path / "explicit"
            options.update(scope="project", path=str(destination))
    result = run_module(agent_case.module, options)
    assert result["changed"] is True, (
        "A first repository installation should report a change."
    )
    assert result["directory"] == str(destination), (
        "The adapter should report its resolved native skill directory."
    )
    assert result["owner"] == agent_case.owner, (
        "The adapter should report the requested agent owner."
    )
    _assert_complete_native_packs(destination, agent_case)
    repeated = run_module(agent_case.module, options)
    assert repeated["changed"] is False, (
        "A second unchanged adapter convergence should report no change."
    )
    assert not any(source["fetched"] for source in repeated["repositories"]), (
        "A second convergence should reuse all repository caches."
    )


@pytest.mark.parametrize("agent_case", AGENT_CASES)
def test_module_updates_and_prunes_support_files(
    tmp_path: Path,
    agent_case: AgentCase,
) -> None:
    """Moving sources replace complete packs and remove retired support files."""
    source = tmp_path / "source"
    url = upstream(source)
    destination = tmp_path / "installed"
    options = {
        "repositories": [url],
        "path": str(destination),
        "cache_dir": str(tmp_path / "cache"),
    }
    run_module(agent_case.module, options)
    (source / "skills/demo/payload.bin").unlink()
    (source / "skills/demo/SKILL.md").write_text("Updated\n", encoding="utf-8")
    commit(source)
    result = run_module(agent_case.module, options)
    assert result["changed"] is True, (
        "Updating a source pack should report a module change."
    )
    assert result["packs"][0]["state"] == "updated", (
        "Updated source content should be classified as an updated pack."
    )
    assert not (destination / "demo/payload.bin").exists(), (
        "Files retired from the source should be pruned from the pack."
    )
    assert (destination / "demo/SKILL.md").read_text(encoding="utf-8") == "Updated\n", (
        "The installed skill document should match the latest source."
    )
    assert run_module(agent_case.module, options)["changed"] is False, (
        "A second convergence after source update should be unchanged."
    )


@pytest.mark.parametrize("agent_case", AGENT_CASES)
def test_cold_and_warm_check_mode_write_nothing(
    tmp_path: Path,
    agent_case: AgentCase,
) -> None:
    """Cold discovery is deferred, and warm update/removal plans leave files untouched."""
    url = upstream(tmp_path / "source")
    cache = tmp_path / "cache"
    destination = tmp_path / "installed"
    options = {"repositories": [url], "path": str(destination), "cache_dir": str(cache)}
    preview = run_module(agent_case.module, {**options, "_ansible_check_mode": True})
    assert preview["changed"] is True, (
        "Cold check mode should report pending repository work."
    )
    assert preview["repositories"][0]["cache_state"] == "missing", (
        "An uncached repository should be identified as missing."
    )
    assert not cache.exists(), "Cold check mode should not create the repository cache."
    assert not destination.exists(), (
        "Cold check mode should not create the skills directory."
    )
    run_module(agent_case.module, options)
    before = filesystem_snapshot(tmp_path)
    assert (
        run_module(agent_case.module, {**options, "_ansible_check_mode": True})[
            "changed"
        ]
        is False
    ), "Warm check mode with no drift should plan no changes."
    assert filesystem_snapshot(tmp_path) == before, (
        "An unchanged warm check should not alter cache or destination files."
    )
    removed = run_module(
        agent_case.module, {**options, "state": "absent", "_ansible_check_mode": True}
    )
    assert removed["removed"] == ["demo"], (
        "Check mode should report the managed pack planned for removal."
    )
    assert filesystem_snapshot(tmp_path) == before, (
        "A planned removal should leave every file and timestamp unchanged."
    )
    (destination / "demo/SKILL.md").write_text("Operator edit\n", encoding="utf-8")
    before = filesystem_snapshot(tmp_path)
    drift = run_module(agent_case.module, {**options, "_ansible_check_mode": True})
    assert drift["packs"][0]["state"] == "updated", (
        "Check mode should classify an edited managed pack as updated."
    )
    assert filesystem_snapshot(tmp_path) == before, (
        "A planned drift repair should not alter any files or timestamps."
    )


def test_codex_goose_shared_ownership_and_final_release(tmp_path: Path) -> None:
    """Shared native agents retain a pack until the final owner releases it."""
    url = upstream(tmp_path / "source")
    destination = tmp_path / "installed"
    options = {
        "repositories": [url],
        "path": str(destination),
        "cache_dir": str(tmp_path / "cache"),
        "cache_max_age": 300,
    }
    run_module(codex_cli_skill_repos, options)
    second = run_module(goose_skill_repos, options)
    assert second["repositories"][0]["fetched"] is False, (
        "Goose should reuse Codex's cached repository fetch."
    )
    manifest = destination / ".agent-skills-git.json"
    assert json.loads(manifest.read_text(encoding="utf-8"))["packs"]["demo"][
        "owners"
    ] == ["codex", "goose"], (
        "The shared manifest should record both Codex and goose as owners."
    )
    (destination / "operator").mkdir()
    (destination / "operator/notes").write_text("Keep me\n", encoding="utf-8")
    assert (
        run_module(codex_cli_skill_repos, {**options, "state": "absent"})["removed"]
        == []
    ), "Releasing Codex should not remove a pack still owned by goose."
    assert (destination / "demo/SKILL.md").exists(), (
        "The shared skill should remain installed until goose releases it."
    )
    assert run_module(goose_skill_repos, {**options, "state": "absent"})["removed"] == [
        "demo"
    ], "Goose's final release should report the removed shared pack."
    assert (destination / "operator/notes").read_text(
        encoding="utf-8"
    ) == "Keep me\n", (
        "Releasing managed packs should preserve the unrelated operator skill."
    )
    assert (
        run_module(goose_skill_repos, {**options, "state": "absent"})["changed"]
        is False
    ), "Repeating the final release should be an unchanged operation."


@pytest.mark.parametrize("agent_case", AGENT_CASES)
def test_project_scope_requires_project_directory(
    agent_case: AgentCase,
) -> None:
    """Every adapter reports a missing project directory through the module API."""
    assert_module_fails(
        agent_case.module,
        {"repositories": [], "scope": "project"},
        "project_dir is required",
    )


def _repository_result_projection(result: dict, commits: dict[str, str]) -> dict:
    """Normalize only environment-derived repository result identities."""
    projected = {
        key: result[key] for key in ("changed", "scope", "state", "owner", "removed")
    }
    projected["directory"] = "<SKILLS_ROOT>"
    projected["repositories"] = [
        {
            **repository,
            "url": "<SOURCE_URL>",
            "slug": "<REPOSITORY_SLUG>",
            "cache_path": "<CACHE_ROOT>/<REPOSITORY_SLUG>",
            "commit": commits[repository["commit"]],
        }
        for repository in result["repositories"]
    ]
    projected["packs"] = [
        {**pack, "repository": "<SOURCE_URL>"} for pack in result["packs"]
    ]
    projected["ignored"] = [
        "<SOURCE_URL>:" + ignored.rsplit(":", maxsplit=1)[1]
        for ignored in result["ignored"]
    ]
    return projected


def test_repository_public_result_lifecycle_snapshot(
    tmp_path: Path, snapshot: SnapshotAssertion
) -> None:
    """Public plans preserve stable fields across cold, present, update and release."""
    source = tmp_path / "source"
    url = upstream(source)
    (source / "skills/notes").mkdir()
    (source / "skills/notes/README").write_text("Not a pack\n", encoding="utf-8")
    first_commit = commit(source)
    cache = tmp_path / "cache"
    destination = tmp_path / "installed"
    options = {"repositories": [url], "path": str(destination), "cache_dir": str(cache)}
    cold = run_module(codex_cli_skill_repos, {**options, "_ansible_check_mode": True})
    assert not cache.exists() and not destination.exists(), (
        "A cold result snapshot must represent a read-only check-mode plan."
    )
    present = run_module(codex_cli_skill_repos, options)
    unchanged = run_module(codex_cli_skill_repos, options)
    assert unchanged["changed"] is False, "The second convergence must be unchanged."
    (source / "skills/demo/SKILL.md").write_text("Updated\n", encoding="utf-8")
    second_commit = commit(source)
    updated = run_module(codex_cli_skill_repos, options)
    assert updated["packs"][0]["state"] == "updated", (
        "The source update must be reflected in the public pack plan."
    )
    assert (destination / "demo/SKILL.md").read_text(encoding="utf-8") == "Updated\n", (
        "The update plan must correspond to installed source bytes."
    )
    removed = run_module(codex_cli_skill_repos, {**options, "state": "absent"})
    assert removed["removed"] == ["demo"] and not (destination / "demo").exists(), (
        "The removal result must correspond to the final managed-pack release."
    )
    results = {
        "cold": cold,
        "present": present,
        "unchanged": unchanged,
        "updated": updated,
        "removed": removed,
    }
    for label, result in results.items():
        assert result["directory"] == str(destination), (
            f"The {label} result must expose the actual resolved destination."
        )
        for repository in result["repositories"]:
            assert repository["url"] == url, (
                "Public sources must retain their identity."
            )
            assert repository["cache_path"] == str(cache / repository["slug"]), (
                "The reported cache path must contain its reported stable slug."
            )
    commits = {first_commit: "<INITIAL_COMMIT>", second_commit: "<UPDATED_COMMIT>"}
    projected = {
        label: _repository_result_projection(result, commits)
        for label, result in results.items()
    }
    assert projected == snapshot, (
        "The normalized public lifecycle result must remain stable."
    )
