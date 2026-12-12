"""Verify rollback at the Git skill publication manifest commit boundary."""

from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_publish,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_pack_publish import (
    manage_skill_repository_packs,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_publication_faults import (
    PublicationFaults,
    RollbackCase,
    assert_recovery_diagnostic,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    GitModule,
    commit,
    prepare_three_pack_update,
    upstream,
)


@pytest.mark.parametrize(
    "error_type", [OSError, ValueError, TypeError, KeyboardInterrupt, SystemExit]
)
def test_manifest_failure_rolls_back_replacements_and_removals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_type: type[BaseException]
) -> None:
    """Writing ownership last restores old packs when the manifest write fails."""
    url = upstream(tmp_path / "source")
    module = GitModule()
    root = str(tmp_path / "installed")
    options = {"repositories": [url], "cache_dir": str(tmp_path / "cache")}
    manage_skill_repository_packs(module, root, "codex", **options)
    original_manifest = (Path(root) / ".agent-skills-git.json").read_bytes()
    (tmp_path / "source/skills/demo/SKILL.md").write_text("new", encoding="utf-8")
    commit(tmp_path / "source")
    write = skill_pack_publish.common.atomic_write_text
    publication_states: list[str] = []
    primary = error_type("manifest write failed")

    def fail_write(path: str, content: str) -> None:
        """Simulate a failure at the manifest commit boundary."""
        if Path(path) != Path(root) / ".agent-skills-git.json":
            write(path, content)
            return
        pack = Path(root) / "demo/SKILL.md"
        publication_states.append(pack.read_text() if pack.exists() else "absent")
        raise primary

    monkeypatch.setattr(skill_pack_publish.common, "atomic_write_text", fail_write)
    with pytest.raises(error_type, match="manifest write failed") as caught:
        manage_skill_repository_packs(module, root, "codex", **options)
    assert caught.value is primary, "Rollback must preserve exception identity."
    assert getattr(caught.value, "__notes__", []) == [], (
        "A successful rollback should not add a recovery diagnostic."
    )
    assert (Path(root) / "demo/SKILL.md").read_text() == "# Fixture\n", (
        "A failed manifest write should restore the previous pack bytes."
    )
    assert (Path(root) / ".agent-skills-git.json").read_bytes() == original_manifest, (
        "A failed manifest write should preserve the original manifest."
    )
    with pytest.raises(error_type, match="manifest write failed") as caught:
        manage_skill_repository_packs(module, root, "codex", state="absent", **options)
    assert caught.value is primary, "Rollback must preserve exception identity."
    assert getattr(caught.value, "__notes__", []) == [], (
        "A successful removal rollback should not add a recovery diagnostic."
    )
    assert (Path(root) / "demo/SKILL.md").exists(), (
        "A failed removal transaction should restore the managed pack."
    )
    assert not list(Path(root).glob(".agent-skills-stage-*")), (
        "A failed transaction should remove all staged directories."
    )
    assert publication_states == ["new", "absent"], (
        "Manifest failures must occur after the replacement and removal swaps."
    )


def _assert_original_packs_survive(root: Path, transaction: Path) -> None:
    """Require original bytes in restored destinations or retained backups."""
    for name in ("alpha", "beta", "gamma"):
        backup = transaction / "backups" / name
        original = backup if backup.exists() else root / name
        assert (original / "SKILL.md").read_text() == "# Fixture\n", (
            f"The original {name} pack must survive in its destination or backup."
        )


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            RollbackCase(
                failed_restores=frozenset({"gamma"}),
                failed_removals=frozenset(),
                operation="restore backup",
                occurrences=1,
                restored_names=("alpha", "beta"),
                gamma_content=None,
            ),
            id="restore-one",
        ),
        pytest.param(
            RollbackCase(
                failed_restores=frozenset(),
                failed_removals=frozenset({"gamma"}),
                operation="remove replacement",
                occurrences=1,
                restored_names=("alpha", "beta"),
                gamma_content="new",
            ),
            id="remove-one",
        ),
        pytest.param(
            RollbackCase(
                failed_restores=frozenset({"alpha", "beta", "gamma"}),
                failed_removals=frozenset(),
                operation="restore backup",
                occurrences=3,
                restored_names=(),
                gamma_content=None,
            ),
            id="restore-all",
        ),
    ],
)
def test_rollback_failures_preserve_publication_error_and_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: RollbackCase,
) -> None:
    """Recovery attempts every pack and retains originals despite failed I/O."""
    root, module, options, manifest = prepare_three_pack_update(tmp_path)
    primary = OSError("original manifest publication failed")
    faults = PublicationFaults(
        root,
        primary,
        expected_documents=dict.fromkeys(("alpha", "beta", "gamma"), "new"),
        failed_restores=case.failed_restores,
        failed_removals=case.failed_removals,
        unreadable_backups=True,
    )
    faults.install(monkeypatch)
    with pytest.raises(OSError, match="original manifest publication failed") as caught:
        manage_skill_repository_packs(module, str(root), "codex", **options)
    assert caught.value is primary, "Rollback must preserve the original error object."
    assert str(caught.value) == "original manifest publication failed", (
        "Rollback failures must not replace the publication error message."
    )
    assert faults.restore_attempts == ["gamma", "beta", "alpha"], (
        "Every backup must get a restoration attempt after another operation fails."
    )
    assert faults.removal_attempts == ["gamma", "beta", "alpha"], (
        "Every replacement must get a removal attempt after another operation fails."
    )
    assert (root / ".agent-skills-git.json").read_bytes() == manifest, (
        "Failed publication must leave ownership metadata unchanged."
    )
    transactions = list(root.glob(".agent-skills-stage-*"))
    assert len(transactions) == 1, "An incomplete rollback must retain its transaction."
    diagnostic = assert_recovery_diagnostic(
        caught.value,
        transactions[0] / "backups",
        (case.operation,),
    )
    assert not faults.inspected_backups, (
        "Reporting the known retained path must not probe unreadable recovery data."
    )
    assert f"{case.occurrences} occurrence(s)" in diagnostic, (
        "The diagnostic should report a bounded count for failed recovery operations."
    )
    _assert_original_packs_survive(root, transactions[0])
    restored = {
        name: (root / name / "SKILL.md").read_text() for name in case.restored_names
    }
    assert restored == dict.fromkeys(case.restored_names, "# Fixture\n"), (
        "Every recoverable pack must be restored after an earlier recovery failure."
    )
    destination_documents = {
        file.parent.name: file.read_text() for file in root.glob("*/SKILL.md")
    }
    assert destination_documents.get("gamma") == case.gamma_content, (
        "Only an undeletable gamma replacement should retain its new installed bytes."
    )


def test_cleanup_failure_does_not_mask_primary_after_new_pack_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the publication error when removal and transaction cleanup fail."""
    source = tmp_path / "source"
    url = upstream(source)
    module = GitModule()
    root = tmp_path / "installed"
    options = {"repositories": [url], "cache_dir": str(tmp_path / "cache")}
    primary = OSError("original manifest publication failed")
    faults = PublicationFaults(
        root,
        primary,
        failed_removals=frozenset({"demo"}),
        fail_cleanup=True,
        credential_marker="remove",
    )
    faults.install(monkeypatch)
    with pytest.raises(OSError, match="original manifest publication failed") as caught:
        manage_skill_repository_packs(module, str(root), "codex", **options)
    assert caught.value is primary, (
        "Cleanup must preserve the original publication exception object."
    )
    assert str(caught.value) == "original manifest publication failed", (
        "Cleanup diagnostics must not replace the primary publication error text."
    )
    assert len(faults.transactions) == 1, "Cleanup must be attempted exactly once."
    assert faults.transactions[0].exists(), (
        "Failed transaction removal must leave a visible recovery location."
    )
    diagnostic = assert_recovery_diagnostic(
        caught.value,
        faults.transactions[0],
        ("remove replacement", "transaction cleanup"),
        prefix="Skill pack rollback recovery incomplete:",
    )
    assert diagnostic.count("occurrence(s)") == 2, (
        "Each failed role needs its own bounded count."
    )


def test_cleanup_failure_after_successful_restore_preserves_primary_and_backups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep original packs and the manifest error when transaction cleanup fails."""
    root, module, options, manifest = prepare_three_pack_update(tmp_path)
    primary = OSError("original manifest publication failed")
    faults = PublicationFaults(
        root,
        primary,
        fail_cleanup=True,
        expected_documents=dict.fromkeys(("alpha", "beta", "gamma"), "new"),
    )
    faults.install(monkeypatch)
    with pytest.raises(OSError, match="original manifest publication failed") as caught:
        manage_skill_repository_packs(module, str(root), "codex", **options)
    assert caught.value is primary, (
        "Cleanup must preserve the original publication exception object."
    )
    assert str(caught.value) == "original manifest publication failed", (
        "The original publication error text should remain primary."
    )
    assert len(faults.transactions) == 1, "Cleanup must be attempted exactly once."
    assert faults.transactions[0].exists(), (
        "The retained transaction path should be available for inspection."
    )
    assert (root / ".agent-skills-git.json").read_bytes() == manifest, (
        "A cleanup failure after rollback must leave ownership unchanged."
    )
    _assert_original_packs_survive(root, faults.transactions[0])
    assert_recovery_diagnostic(
        caught.value,
        faults.transactions[0],
        ("transaction cleanup",),
        prefix="Skill pack transaction cleanup incomplete:",
    )


def test_successful_publication_surfaces_transaction_cleanup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed transaction cleanup must surface after successful publication."""
    module = GitModule()
    url = upstream(tmp_path / "source")
    root = tmp_path / "installed"
    options = {"repositories": [url], "cache_dir": str(tmp_path / "cache")}
    cleanup_error = OSError(5, "transaction cleanup failed")
    faults = PublicationFaults(root, cleanup_error=cleanup_error)
    faults.install(monkeypatch)
    with pytest.raises(OSError, match="transaction cleanup failed") as caught:
        manage_skill_repository_packs(module, str(root), "codex", **options)
    assert caught.value is cleanup_error, (
        "A successful publish with failed cleanup must surface that cleanup error."
    )
    assert len(faults.transactions) == 1, "Cleanup must be attempted exactly once."
    assert faults.transactions[0].exists(), (
        "A failed cleanup should retain the transaction path."
    )
    assert_recovery_diagnostic(
        caught.value,
        faults.transactions[0],
        ("transaction cleanup",),
        prefix="Skill pack transaction cleanup incomplete:",
    )
