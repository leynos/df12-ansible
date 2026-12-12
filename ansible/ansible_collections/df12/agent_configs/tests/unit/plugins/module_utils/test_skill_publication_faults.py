"""Inject scoped filesystem faults at skill publication transaction boundaries."""

from __future__ import annotations

import dataclasses
import typing as typ
from pathlib import Path
from types import SimpleNamespace

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_publish,
    skill_repo_cache,
)


@dataclasses.dataclass(frozen=True, slots=True)
class RollbackCase:
    """One normative recovery failure and its expected filesystem outcome.

    Attributes
    ----------
    failed_restores, failed_removals : frozenset[str]
        Pack names whose respective operation fails.
    operation : str
        Required diagnostic category.
    occurrences : int
        Required count for the injected operation/error category.
    restored_names : tuple[str, ...]
        Recoverable packs required at their native destinations.
    gamma_content : str or None
        Expected gamma document bytes, or absence of that installed document.
    """

    failed_restores: frozenset[str]
    failed_removals: frozenset[str]
    operation: str
    occurrences: int
    restored_names: tuple[str, ...]
    gamma_content: str | None


@dataclasses.dataclass(slots=True)
class PublicationFaults:
    """Configure publication/recovery failures and record each attempted operation.

    Fault roles distinguish the manifest commit, backup restoration, replacement
    removal and transaction cleanup. Real filesystem operations remain active
    unless the named role is explicitly configured to fail. Patches affect the
    publication module's shutil reference, never the global shutil module.

    Parameters
    ----------
    root
        Destination whose transaction operations this fixture owns.
    primary
        Optional original manifest exception, preserved by identity.
    expected_documents
        Installed documents required before the manifest failure is injected.
    failed_restores, failed_removals
        Pack names whose backup renames or replacement removals must fail.
    fail_cleanup
        Whether final transaction removal must fail.
    cleanup_error
        Explicit cleanup exception when its identity is under test.
    unreadable_backups
        Whether attempts to enumerate retained backups should fail.
    blob_error
        Optional Git error injected at the first cat-file blob read.
    blob_reads
        Blob argument vectors observed at the injected fault boundary.
    credential_marker
        Marker for private nested removal credentials in redaction assertions.
    """

    root: Path
    primary: OSError | None = None
    expected_documents: dict[str, str] = dataclasses.field(default_factory=dict)
    failed_restores: frozenset[str] = frozenset()
    failed_removals: frozenset[str] = frozenset()
    fail_cleanup: bool = False
    cleanup_error: OSError | None = None
    unreadable_backups: bool = False
    blob_error: ValueError | None = None
    blob_reads: list[tuple[str, ...]] = dataclasses.field(
        default_factory=list, init=False
    )
    credential_marker: str = "nested"
    restore_attempts: list[str] = dataclasses.field(default_factory=list, init=False)
    removal_attempts: list[str] = dataclasses.field(default_factory=list, init=False)
    transactions: list[Path] = dataclasses.field(default_factory=list, init=False)
    inspected_backups: list[Path] = dataclasses.field(default_factory=list, init=False)
    _read: cabc.Callable[..., bytes] = dataclasses.field(
        default_factory=lambda: skill_repo_cache.CachedRepository.read, init=False
    )
    _rename: cabc.Callable[[Path, Path], Path] = dataclasses.field(
        default_factory=lambda: Path.rename, init=False
    )
    _iterdir: cabc.Callable[[Path], cabc.Iterator[Path]] = dataclasses.field(
        default_factory=lambda: Path.iterdir, init=False
    )
    _remove: cabc.Callable[[Path], None] = dataclasses.field(
        default_factory=lambda: skill_pack_publish.shutil.rmtree, init=False
    )
    _write: cabc.Callable[[str, str], None] = dataclasses.field(
        default_factory=lambda: skill_pack_publish.common.atomic_write_text, init=False
    )

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Install this fixture's operation hooks with automatic pytest restoration.

        Parameters
        ----------
        monkeypatch
            Pytest-owned patch lifetime for these filesystem hooks.
        """
        monkeypatch.setattr(
            skill_pack_publish.common, "atomic_write_text", self._manifest
        )

        def restore(path: Path, target: Path) -> Path:
            """Bind the fixture without changing Path descriptor semantics.

            Returns
            -------
            Path
                Result of the configured backup-restoration operation.
            """
            return self._restore(path, target)

        def inspect(path: Path) -> cabc.Iterator[Path]:
            """Record inspection with the original Path descriptor binding.

            Returns
            -------
            Iterator of Path
                Entries returned by the configured inspection operation.
            """
            return self._inspect(path)

        def read(
            repository: skill_repo_cache.CachedRepository, *arguments: str
        ) -> bytes:
            """Retain the cached repository method contract at the blob boundary.

            Returns
            -------
            bytes
                Source content returned by the configured Git read.
            """
            return self._read_blob(repository, *arguments)

        monkeypatch.setattr(skill_repo_cache.CachedRepository, "read", read)
        monkeypatch.setattr(Path, "rename", restore)
        monkeypatch.setattr(Path, "iterdir", inspect)
        monkeypatch.setattr(
            skill_pack_publish, "shutil", SimpleNamespace(rmtree=self._remove_path)
        )

    def _read_blob(
        self, repository: skill_repo_cache.CachedRepository, *arguments: str
    ) -> bytes:
        """Inject selected Git blob errors while delegating other reads.

        Returns
        -------
        bytes
            Unchanged object bytes when the configured fault does not apply.
        """
        if arguments[:2] == ("cat-file", "blob") and self.blob_error is not None:
            self.blob_reads.append(arguments)
            raise self.blob_error
        return self._read(repository, *arguments)

    def _manifest(self, path: str, content: str) -> None:
        """Fail the manifest commit after checking installed documents."""
        if (
            Path(path) == self.root / ".agent-skills-git.json"
            and self.primary is not None
        ):
            actual = {
                name: (self.root / name / "SKILL.md").read_text()
                for name in self.expected_documents
            }
            assert actual == self.expected_documents, (
                "The failure must follow real pack publication."
            )
            raise self.primary
        self._write(path, content)

    def _restore(self, path: Path, target: Path) -> Path:
        """Record backup restoration while failing selected pack names.

        Returns
        -------
        Path
            Destination returned by a successful real rename.

        Raises
        ------
        OSError
            When a configured backup restoration fails.
        """
        if path.parent.name == "backups":
            self.restore_attempts.append(path.name)
            if path.name in self.failed_restores:
                message = (
                    "backup restore failed "
                    "https://nested-user:nested-token@example.invalid/"
                )
                raise OSError(5, message)
        return self._rename(path, target)

    def _inspect(self, path: Path) -> cabc.Iterator[Path]:
        """Record retained-backup inspection without disturbing other reads.

        Returns
        -------
        Iterator of Path
            Original directory entries when inspection is permitted.

        Raises
        ------
        OSError
            When retained backups are configured to be unreadable.
        """
        if self.unreadable_backups and path.name == "backups":
            self.inspected_backups.append(path)
            message = "recovery directory cannot be inspected"
            raise OSError(message)
        return self._iterdir(path)

    def _remove_path(self, path: Path) -> None:
        """Dispatch removal by its explicit transaction or replacement role."""
        role = self._removal_role(path)
        operations = {
            "transaction": self._remove_transaction,
            "replacement": self._remove_replacement,
            "other": self._remove,
        }
        operations[role](path)

    def _removal_role(self, path: Path) -> str:
        """Classify direct children of the owned destination.

        Returns
        -------
        str
            Transaction, replacement or other removal role.
        """
        if path.parent != self.root:
            return "other"
        if path.name.startswith(".agent-skills-stage-"):
            return "transaction"
        return "replacement"

    def _remove_replacement(self, path: Path) -> None:
        """Record replacement deletions and reject configured names.

        Raises
        ------
        OSError
            When the replacement is configured to resist removal.
        """
        self.removal_attempts.append(path.name)
        if path.name in self.failed_removals:
            marker = self.credential_marker
            message = (
                "replacement removal failed "
                f"https://{marker}-user:{marker}-token@example.invalid/"
            )
            raise OSError(5, message)
        self._remove(path)

    def _remove_transaction(self, path: Path) -> None:
        """Record cleanup while preserving a supplied error identity.

        Raises
        ------
        OSError
            When the configured transaction cleanup fails.
        """
        self.transactions.append(path)
        if self.cleanup_error is not None:
            raise self.cleanup_error
        if self.fail_cleanup:
            message = (
                "transaction cleanup failed "
                "https://cleanup-user:cleanup-token@example.invalid/"
            )
            raise OSError(5, message)
        self._remove(path)


def assert_recovery_diagnostic(
    error: BaseException,
    target: Path,
    categories: tuple[str, ...],
    *,
    prefix: str = "Skill pack rollback recovery incomplete:",
) -> str:
    """Assert the operator's bounded recovery-location and credential-safety contract.

    Parameters
    ----------
    error
        Original failure carrying the single recovery note.
    target
        Retained backup or transaction path that operators must be able to find.
    categories
        Failed operation roles required in the note.
    prefix
        Stable rollback or transaction-cleanup diagnostic prefix.

    Returns
    -------
    str
        Validated note for scenario-specific failure-count assertions.
    """
    notes = getattr(error, "__notes__", [])
    assert len(notes) == 1, (
        "Recovery failure should add exactly one bounded diagnostic."
    )
    diagnostic = notes[0]
    assert diagnostic.startswith(prefix), (
        "Recovery diagnostics need their recognized prefix."
    )
    assert str(target) in diagnostic, (
        "Operators must be able to locate retained recovery data."
    )
    assert all(category in diagnostic for category in categories), (
        "Every failed operation must be identified."
    )
    assert "OSError" in diagnostic, (
        "Recovery diagnostics must report the error category."
    )
    assert "errno=5" in diagnostic, (
        "Recovery diagnostics must report the injected I/O errno."
    )
    for marker in (
        "nested-user",
        "nested-token",
        "remove-user",
        "remove-token",
        "cleanup-user",
        "cleanup-token",
        "example.invalid",
    ):
        assert marker not in diagnostic, (
            "Recovery diagnostics must omit nested private error content."
        )
    return diagnostic
