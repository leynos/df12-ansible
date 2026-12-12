"""Preserve Git blob failures when staging cleanup also fails."""

from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_publish as publisher,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_errors,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils import (
    test_skill_repo_fixtures as fixtures,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_publication_faults import (
    PublicationFaults,
    assert_recovery_diagnostic,
)


def test_blob_read_error_survives_transaction_cleanup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the exact Git error when staging-directory cleanup also fails."""
    source = tmp_path / "source"
    url = fixtures.upstream(source)
    module = fixtures.GitModule()
    root = tmp_path / "installed"
    options = {
        "repositories": [{"url": url, "refresh": "always"}],
        "cache_dir": str(tmp_path / "cache"),
        "cache_max_age": 0,
    }
    publisher.manage_skill_repository_packs(module, str(root), "codex", **options)
    original_pack = fixtures.snapshot(root / "demo")
    manifest_path = root / ".agent-skills-git.json"
    original_manifest = fixtures.snapshot(manifest_path)

    (source / "skills/demo/SKILL.md").write_text("# Updated\n", encoding="utf-8")
    fixtures.commit(source)
    primary = skill_repo_errors.SkillRepositoryError("fixture Git blob failure")
    faults = PublicationFaults(root, blob_error=primary, fail_cleanup=True)
    faults.install(monkeypatch)

    with pytest.raises(skill_repo_errors.SkillRepositoryError) as caught:
        publisher.manage_skill_repository_packs(module, str(root), "codex", **options)

    assert caught.value is primary, "The original Git error object must be preserved."
    assert type(caught.value) is skill_repo_errors.SkillRepositoryError, (
        "Cleanup must not replace the Git error with its OSError."
    )
    assert str(caught.value) == "fixture Git blob failure", (
        "The original Git error message must remain unchanged."
    )
    assert len(faults.blob_reads) == 1, (
        "The injected failure should stop staging on the first blob read."
    )
    assert faults.blob_reads[0][:2] == ("cat-file", "blob"), (
        "The injected error should apply only to cat-file blob reads."
    )
    assert len(faults.transactions) == 1, "Cleanup must be attempted exactly once."
    assert faults.transactions[0].exists(), (
        "The failed cleanup must leave its transaction available."
    )
    diagnostic = assert_recovery_diagnostic(
        caught.value,
        faults.transactions[0],
        ("transaction cleanup",),
        prefix="Skill pack transaction cleanup incomplete:",
    )
    assert "Transaction cleanup target:" in diagnostic, (
        "The diagnostic should label the retained transaction location."
    )
    assert fixtures.snapshot(root / "demo") == original_pack, (
        "A staging read failure must leave the installed pack unchanged."
    )
    assert fixtures.snapshot(manifest_path) == original_manifest, (
        "A staging read failure must leave ownership metadata unchanged."
    )
