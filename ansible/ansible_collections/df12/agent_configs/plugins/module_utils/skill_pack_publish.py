"""Converge repository-owned packs with shared cache and destination locks.

The manifest is the ownership boundary. Staged sibling directories and retained
backups allow rollback of every replacement if publication or manifest writing
fails. Only repository adapters call this engine; individual-skill APIs retain
their existing content-writing contract.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import hashlib
import json
import os
import shutil
import tempfile
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import types

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    file_lock as locks,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_discovery as pack_discovery,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_inventory as pack_inventory,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_manifest as pack_manifest,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_materialize as pack_materialize,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_cache as repo_cache,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_errors as repo_errors,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_sources as repo_sources,
)


class RepositoryOptions(typ.TypedDict, total=False):
    """Keyword options accepted by the shared repository-pack engine."""

    repositories: list
    cache_dir: str | None
    cache_max_age: int
    state: str
    conflict: str
    coordinated_owners: list[str]


def _validate_coordinated_owners(peers: object) -> None:
    """Validate explicitly coordinated owner IDs without consulting a manifest."""
    if not isinstance(peers, list):
        repo_errors.reject("coordinated_owners must be a list of owner identifiers")
    for peer in peers:
        if not isinstance(peer, str) or not peer.strip():
            repo_errors.reject("coordinated_owners requires non-empty strings")


def _validate_options(owner: str, options: RepositoryOptions) -> None:
    """Validate engine options before invoking Git or changing directories."""
    if not isinstance(owner, str) or not owner.strip():
        repo_errors.reject("owner must be a non-empty string")
    age = options.get("cache_max_age", 0)
    if not isinstance(age, int) or isinstance(age, bool):
        repo_errors.reject("cache_max_age must be a non-negative integer")
    if age < 0:
        repo_errors.reject("cache_max_age must be a non-negative integer")
    if options.get("state", "present") not in {"present", "absent"}:
        repo_errors.reject("Invalid skill repository state")
    if options.get("conflict", "fail") not in {"fail", "adopt"}:
        repo_errors.reject("Invalid skill repository conflict policy")
    _validate_coordinated_owners(options.get("coordinated_owners", []))
    repo_sources.normalize_repositories(options.get("repositories", []))


def _remove_path(path: Path) -> None:
    """Delete one owned path without following a replaced pack's symlink."""
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def _attempt_rollback(
    failures: list[tuple[str, OSError]],
    category: str,
    operation: cabc.Callable[[], object],
) -> None:
    """Record one recovery error without stopping later operations."""
    try:
        operation()
    except OSError as error:
        failures.append((category, error))


@dataclasses.dataclass(slots=True)
class _PublicationTransaction:
    """Own the staged publication, swaps, rollback, and transaction cleanup."""

    root: Path
    path: Path = dataclasses.field(init=False)
    installed: list[str] = dataclasses.field(default_factory=list)
    backed_up: list[str] = dataclasses.field(default_factory=list)
    failures: list[tuple[str, OSError]] = dataclasses.field(default_factory=list)
    cleanup_path: str | None = None

    def __post_init__(self) -> None:
        """Create private staging and backup directories for this transaction."""
        self.path = Path(tempfile.mkdtemp(prefix=".agent-skills-stage-", dir=self.root))
        (self.path / "staged").mkdir(mode=0o700)
        (self.path / "backups").mkdir(mode=0o700)

    def __enter__(self) -> _PublicationTransaction:
        """Enter the private publication transaction.

        Returns
        -------
        _PublicationTransaction
            Owner of the temporary directories and rename history.
        """
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        error: BaseException | None,
        _traceback: types.TracebackType | None,
    ) -> typ.Literal[False]:
        """Finalize publication or recover any failure in the active transaction.

        Returns
        -------
        Literal[False]
            Never suppress the exception raised by the publication body.
        """
        if error is None:
            self._cleanup()
        else:
            self._recover(error)
        return False

    def stage(self, packs: list[pack_discovery.SkillPack]) -> None:
        """Materialize every replacement before changing destination packs."""
        for pack in packs:
            pack_materialize.materialize_skill_pack(
                pack, self.path / "staged" / pack.name
            )

    def swap(self, names: list[str]) -> None:
        """Move each prior pack aside before publishing its staged replacement."""
        for name in names:
            destination = self.root / name
            if destination.exists() or destination.is_symlink():
                destination.rename(self.path / "backups" / name)
                self.backed_up.append(name)
            staged = self.path / "staged" / name
            if staged.exists():
                staged.rename(destination)
                self.installed.append(name)

    def _rollback(self) -> list[tuple[str, OSError]]:
        """Attempt every reverse swap despite individual failures.

        Returns
        -------
        list of tuple of str and OSError
            Failed recovery operations with their original I/O errors.
        """
        failures = []
        for name in reversed(self.installed):
            _attempt_rollback(
                failures,
                "remove replacement",
                functools.partial(_remove_path, self.root / name),
            )
        for name in reversed(self.backed_up):
            backup = self.path / "backups" / name
            _attempt_rollback(
                failures,
                "restore backup",
                functools.partial(backup.rename, self.root / name),
            )
        return failures

    def _recover(self, primary: BaseException) -> None:
        """Restore originals and annotate the primary if recovery is incomplete."""
        self.failures = self._rollback()
        if not self.failures or not self.backed_up:
            self._cleanup(primary)
        if self.failures:
            retained_backups = (
                str(self.path / "backups")
                if self.backed_up and self.cleanup_path is None
                else None
            )
            primary.add_note(
                repo_errors.rollback_recovery_note(
                    self.failures, retained_backups, self.cleanup_path
                )
            )

    def _cleanup(self, primary: BaseException | None = None) -> None:
        """Remove temporary state while preserving an existing primary error.

        Raises
        ------
        OSError
            When cleanup fails without an existing publication error.
        """
        try:
            shutil.rmtree(self.path)
        except OSError as error:
            self.failures.append(("transaction cleanup", error))
            self.cleanup_path = str(self.path)
            if primary is None:
                error.add_note(
                    repo_errors.rollback_recovery_note(
                        self.failures, None, self.cleanup_path
                    )
                )
                raise


def _apply_publication(root: Path, plan: pack_manifest.PublicationPlan) -> None:
    """Stage every pack, swap destinations, then write the manifest last."""
    root.mkdir(mode=0o755, parents=True, exist_ok=True)
    with _PublicationTransaction(root) as transaction:
        transaction.stage(plan.replacements)
        transaction.swap([pack.name for pack in plan.replacements] + plan.removed)
        common.atomic_write_text(
            str(root / pack_manifest.MANIFEST),
            json.dumps(plan.manifest, indent=2, sort_keys=True) + "\n",
        )


@dataclasses.dataclass(slots=True)
class _SourcePlan:
    """Resolved source content and incomplete check-mode selections."""

    packs: list[pack_discovery.SkillPack] = dataclasses.field(default_factory=list)
    repositories: list[dict] = dataclasses.field(default_factory=list)
    ignored: list[str] = dataclasses.field(default_factory=list)
    pending: list[dict] = dataclasses.field(default_factory=list)


def _collect_packs(
    module: repo_cache.RepositoryModule, options: RepositoryOptions, cache: Path
) -> _SourcePlan:
    """Resolve selections and reject duplicate published names.

    Returns
    -------
    _SourcePlan
        Complete cached content and pending check-mode sources.
    """
    plan = _SourcePlan()
    names = {}
    for spec in repo_sources.normalize_repositories(options.get("repositories", [])):
        repository = repo_cache.resolve_repository(
            module, spec, cache, options.get("cache_max_age", 0)
        )
        plan.repositories.append(repository.result())
        if repository.cache_state != "ready":
            plan.pending.append({
                "name": None,
                "repository": spec.url,
                "state": "pending",
            })
            continue
        _collect_ready_repository(plan, names, repository)
    return plan


def _collect_ready_repository(
    plan: _SourcePlan, names: dict[str, str], repository: repo_cache.CachedRepository
) -> None:
    """Validate cached packs before registering their unique published names."""
    discovered, excluded = pack_discovery.discover_skill_packs(repository)
    plan.ignored.extend(excluded)
    for pack in discovered:
        _register_pack_name(names, pack)
        plan.packs.append(pack)


def _register_pack_name(names: dict[str, str], pack: pack_discovery.SkillPack) -> None:
    """Reject cross-source name collisions before adding a pack to the plan."""
    source = pack.repository.spec.url
    if pack.name in names:
        repo_errors.reject(
            f"Duplicate skill name {pack.name}: {names[pack.name]} and {source}"
        )
    names[pack.name] = source


def _destination_lock(
    module: repo_cache.RepositoryModule, root: Path
) -> contextlib.AbstractContextManager:
    """Select a writable destination lock only outside check mode.

    Returns
    -------
    ContextManager
        Private lock context, or a no-write check-mode context.
    """
    # Repository cache overrides must not create separate publication mutexes
    # for agents writing the same destination as the same managed user.
    cache = Path("~/.cache/agent-skills-git").expanduser().absolute()
    repo_cache.prepare_cache_directory(cache, check_mode=module.check_mode)
    if module.check_mode:
        return contextlib.nullcontext()
    digest = hashlib.sha256(os.fsencode(root)).hexdigest()
    return locks.exclusive_lock(cache / "locks" / f"destination-{digest}.lock")


def manage_skill_repository_packs(
    module: repo_cache.RepositoryModule,
    skills_root: str,
    owner: str,
    **options: typ.Unpack[RepositoryOptions],
) -> dict:
    """Manage complete repository skill packs for one agent owner.

    Parameters
    ----------
    module
        Ansible module providing check mode and command execution.
    skills_root
        Agent's resolved native skill root, with explicit path precedence.
    owner
        Non-empty identifier for this agent's manifest ownership.
    **options
        Repository URL strings or mappings (repositories), shared managed-user
        cache path (cache_dir), fetch age in seconds (cache_max_age), present or
        absent state, and fail or adopt conflict policy. Defaults are an empty
        selection, ~/.cache/agent-skills-git, zero age, present, and fail.

    Returns
    -------
    dict
        Changed status, directory, repositories, pack states, removed names,
        and ignored non-pack source children. Uncached check-mode sources have
        pending discovery with a missing or stale cache state.

    Notes
    -----
    Invalid selections raise ValueError through the shared validation helpers.
    Filesystem failures raise OSError after rolling back publication swaps.
    """
    _validate_options(owner, options)
    root = pack_inventory.resolve_skills_root(Path(skills_root).expanduser().absolute())
    cache = (
        Path(options.get("cache_dir") or "~/.cache/agent-skills-git")
        .expanduser()
        .absolute()
    )
    release = options.get("state", "present") == "absent"
    sources = _SourcePlan() if release else _collect_packs(module, options, cache)
    request = pack_manifest.OwnerRequest(
        owner,
        options.get("conflict", "fail"),
        release,
        not sources.pending,
        frozenset(options.get("coordinated_owners", [])),
    )
    with _destination_lock(module, root):
        pack_inventory.resolve_skills_root(root)
        plan = pack_manifest.build_publication_plan(root, sources.packs, request)
        if plan.changed and not module.check_mode:
            _apply_publication(root, plan)
    cache_changed = any(source["cache_changed"] for source in sources.repositories)
    return {
        "changed": any((plan.changed, bool(sources.pending), cache_changed)),
        "directory": str(root),
        "repositories": sources.repositories,
        "packs": plan.packs + sources.pending,
        "removed": plan.removed,
        "ignored": sources.ignored,
    }
