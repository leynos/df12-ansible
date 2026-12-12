"""Verify interrupted bare-cache construction never publishes incomplete paths."""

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
    upstream,
)


@pytest.mark.parametrize("phase", ["before-init", "after-init", "after-origin"])
def test_interrupted_initialization_preserves_an_absent_final_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    """A retry must succeed after an interrupted real Git initialization step."""
    spec = normalize_repositories([upstream(tmp_path / "source")])[0]
    cache = tmp_path / "cache"
    module = GitModule()
    run = module.run_command
    primary = OSError(f"interrupted {phase}")
    interrupted_operation = {"after-init": "init", "after-origin": "remote"}.get(phase)

    def interrupt(arguments: list[str], **options: object) -> tuple:
        """Interrupt before init or after the selected real Git operation."""
        operation = arguments[3]
        if phase == "before-init" and operation == "init":
            raise primary
        result = run(arguments, **options)
        if operation == interrupted_operation:
            raise primary
        return result

    with monkeypatch.context() as patch:
        patch.setattr(module, "run_command", interrupt)
        with pytest.raises(OSError, match=f"interrupted {phase}") as caught:
            resolve_repository(module, spec, cache, 300)
    assert caught.value is primary, "Initialization must preserve the original error."
    assert not (cache / spec.slug).exists(), (
        "Incomplete initialization must never occupy the final cache path."
    )
    assert not list(cache.glob(f".{spec.slug}-init-*")), (
        "Failed initialization must clean its private staging directory."
    )
    completed = resolve_repository(module, spec, cache, 300)
    assert completed.cache_changed and completed.commit, (
        "A later convergence must initialize and fetch without operator cleanup."
    )
    unchanged = resolve_repository(module, spec, cache, 300)
    assert not unchanged.cache_changed and not unchanged.fetched, (
        "Successful initialization must support unchanged cache reuse."
    )


def test_check_mode_does_not_initialize_a_bare_cache(tmp_path: Path) -> None:
    """Remote planning leaves both final and staging cache paths absent."""
    spec = normalize_repositories([upstream(tmp_path / "source")])[0]
    cache = tmp_path / "cache"
    planned = resolve_repository(GitModule(check_mode=True), spec, cache, 300)
    assert planned.cache_state == "missing", (
        "Cold check mode must plan a missing cache."
    )
    assert not cache.exists(), (
        "Check mode must not create cache or staging directories."
    )


def test_check_mode_does_not_create_publication_locks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A custom repository cache must not cause default publication lock writes."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    root, cache = tmp_path / "installed", tmp_path / "custom-cache"
    manage_skill_repository_packs(
        GitModule(check_mode=True),
        str(root),
        "codex",
        repositories=[upstream(tmp_path / "source")],
        cache_dir=str(cache),
    )
    assert not home.exists(), "Check mode must not create per-user publication locks."
    assert not cache.exists(), "Check mode must not create the overridden cache."
    assert not root.exists(), "Check mode must not create the skill destination."
