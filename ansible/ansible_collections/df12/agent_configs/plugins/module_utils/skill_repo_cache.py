"""Cache skill-pack Git objects under source locks and private ref namespaces."""

from __future__ import annotations

import dataclasses
import json
import re
import tempfile
import time
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .skill_repo_transport import RepositoryModule as RepositoryModule

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    file_lock as locks,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_errors as repo_errors,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_sources as repo_sources,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_transport as repo_transport,
)

from .skill_cache_directory import prepare_cache_directory as prepare_cache_directory


@dataclasses.dataclass(frozen=True, slots=True)
class CacheRefreshPolicy:
    """Pair cache freshness with the wall clock used to measure it.

    Parameters
    ----------
    max_age : int
        Seconds during which an always-refresh ref reuses its successful fetch.
    clock : callable, optional
        Wall-clock provider for both age checks and successful-fetch timestamps.
        Defaults to the real wall clock selected when the policy is constructed.

    Examples
    --------
    >>> policy = CacheRefreshPolicy(300, lambda: 1000.0)
    >>> policy.max_age, policy.clock()
    (300, 1000.0)
    """

    max_age: int
    clock: cabc.Callable[[], float] = dataclasses.field(
        default_factory=lambda: time.time
    )


@dataclasses.dataclass(slots=True)
class CachedRepository:
    """One resolved repository and its cache-only convergence evidence."""

    module: RepositoryModule
    binary: str
    spec: repo_sources.RepositorySpec
    path: Path
    commit: str | None = None
    fetched: bool = False
    cache_changed: bool = False
    cache_state: str = "missing"

    def git(
        self,
        *arguments: str,
        optional: bool = False,
        environment: dict[str, str] | None = None,
    ) -> bytes | None:
        """Run Git without prompts and return byte-exact output.

        Parameters
        ----------
        arguments
            Git arguments after the bare repository selection.
        optional
            Return none rather than raise for an absent object or ref.
        environment
            Child-only transport overrides; prompting is always disabled.

        Returns
        -------
        bytes or None
            Raw output, or none for an optional command failure.

        Notes
        -----
        Required command failures are rejected without exposing credentials.
        """
        status, output, _ = self.module.run_command(
            [self.binary, "--git-dir", str(self.path), *arguments],
            environ_update={**(environment or {}), "GIT_TERMINAL_PROMPT": "0"},
            encoding=None,
        )
        if status:
            if optional:
                return None
            # Fetch's reflog setting precedes its operation in the argument list.
            command_arguments = arguments
            while command_arguments[0] == "-c":
                command_arguments = command_arguments[2:]
            repo_errors.reject(
                f"Git {command_arguments[0]} failed for {self.spec.url} (exit {status})"
            )
        return output

    def read(self, *arguments: str) -> bytes:
        """Read required Git output as bytes.

        Parameters
        ----------
        arguments
            Arguments identifying an existing object or tree.

        Returns
        -------
        bytes
            Exact Git output.
        """
        output = self.git(*arguments)
        return typ.cast("bytes", output)

    def result(self) -> dict:
        """Describe this source without leaking transport credentials.

        Returns
        -------
        dict
            Repository identity, cache location, ref, commit, and refresh result.
        """
        return {
            "url": self.spec.url,
            "slug": self.spec.slug,
            "cache_path": str(self.path),
            "version": self.spec.version,
            "commit": self.commit,
            "fetched": self.fetched,
            "cache_changed": self.cache_changed,
            "cache_state": self.cache_state,
        }


def _cached_commit(repository: CachedRepository) -> str | None:
    """Read the private ref or an existing full commit object.

    Returns
    -------
    str or None
        Existing commit, or none when the selected ref is absent.
    """
    reference = repository.spec.ref
    if re.fullmatch(r"[0-9a-fA-F]{40}", repository.spec.version):
        reference = repository.spec.version
    output = repository.git(
        "rev-parse", "--verify", f"{reference}^{{commit}}", optional=True
    )
    return output.decode().strip() if output else None


def _validate_cache(repository: CachedRepository) -> bool:
    """Reject non-bare paths and mismatched origins before reusing objects.

    Returns
    -------
    bool
        Whether an existing bare cache has the expected origin.
    """
    if not repository.path.exists() and not repository.path.is_symlink():
        return False
    if repository.path.is_symlink():
        repo_errors.reject("Repository cache must not be a symlink")
    bare = repository.git("rev-parse", "--is-bare-repository", optional=True)
    if bare != b"true\n":
        repo_errors.reject(f"Non-bare repository cache at {repository.path}")
    origin = repository.read("config", "--get", "remote.origin.url")
    actual = origin.decode().strip()
    # Stored origins are canonical already; normalizing twice loses literal suffixes.
    if actual != repository.spec.url:
        actual = repo_sources.normalize_repository_url(actual)
    if actual != repository.spec.url:
        repo_errors.reject(
            f"Repository slug collision: {actual} and {repository.spec.url}"
        )
    return True


def _transport(repository: CachedRepository) -> tuple[str, dict[str, str]]:
    """Prepare child-only transport policy with read-only Git configuration.

    Returns
    -------
    tuple[str, dict[str, str]]
        Credential-free argument and private child environment.
    """
    return repo_transport.prepare_transport(
        repository.spec.transport,
        lambda args, env: repository.git(
            "config", *args, optional=True, environment=env
        ),
    )


def _remote_commit(repository: CachedRepository) -> str:
    """Resolve an advertised remote commit without creating local objects.

    Returns
    -------
    str
        Remote advertised commit or explicitly requested full identifier.
    """
    version = repository.spec.version
    if re.fullmatch(r"[0-9a-fA-F]{40}", version):
        return version.lower()
    url, environment = _transport(repository)
    status, output, _ = repository.module.run_command(
        [
            repository.binary,
            "ls-remote",
            "--",
            url,
            version,
            f"refs/heads/{version}",
            f"refs/tags/{version}",
            f"refs/tags/{version}^{{}}",
        ],
        environ_update=environment,
    )
    if status:
        repo_errors.reject(
            f"Git ls-remote failed for {repository.spec.url} (exit {status})"
        )
    refs = dict(line.split()[::-1] for line in output.splitlines() if line.strip())
    for reference in (
        f"refs/tags/{version}^{{}}",
        version,
        f"refs/heads/{version}",
        f"refs/tags/{version}",
    ):
        if reference in refs:
            return refs[reference]
    return repo_errors.reject(f"Remote version not found for {repository.spec.url}")


def _fetch_times(repository: CachedRepository) -> dict[str, float]:
    """Read successful-fetch timestamps for this cache's private ref namespace.

    Returns
    -------
    dict[str, float]
        Persisted wall-clock timestamps, or an empty mapping for a new cache.
    """
    state_path = repository.path / "agent-skills-fetch.json"
    return (
        json.loads(state_path.read_text(encoding="utf-8"))
        if state_path.exists()
        else {}
    )


def _should_fetch(
    repository: CachedRepository,
    before: str | None,
    policy: CacheRefreshPolicy,
) -> bool:
    """Apply the same ref-refresh policy to planning and actual convergence.

    Returns
    -------
    bool
        Whether a missing, mutable, or expired ref requires fetching. Future
        timestamps are untrusted, and zero age never suppresses refresh.
    """
    if before is None:
        return True
    if repository.spec.refresh == "missing" or re.fullmatch(
        r"[0-9a-fA-F]{40}", repository.spec.version
    ):
        return False
    elapsed = policy.clock() - _fetch_times(repository).get(repository.spec.ref, 0)
    return not (policy.max_age > 0 and 0 <= elapsed < policy.max_age)


def _refresh(repository: CachedRepository, policy: CacheRefreshPolicy) -> None:
    """Fetch when the selected ref is absent or its refresh window expired."""
    before = _cached_commit(repository)
    if _should_fetch(repository, before, policy):
        timestamps = _fetch_times(repository)
        url, environment = _transport(repository)
        repository.git(
            "-c",
            "core.logAllRefUpdates=false",
            "fetch",
            "--depth",
            "1",
            "--no-tags",
            "--no-write-fetch-head",
            url,
            f"+{repository.spec.version}:{repository.spec.ref}",
            environment=environment,
        )
        repository.fetched = True
        timestamps[repository.spec.ref] = policy.clock()
        common.atomic_write_text(
            str(repository.path / "agent-skills-fetch.json"),
            json.dumps(timestamps, sort_keys=True) + "\n",
        )
    repository.commit = _cached_commit(repository)
    repository.cache_changed |= before != repository.commit
    repository.cache_state = "ready"


def resolve_repository(
    module: RepositoryModule,
    spec: repo_sources.RepositorySpec,
    cache_dir: Path,
    cache_max_age: int | CacheRefreshPolicy,
) -> CachedRepository:
    """Resolve one source under a private cache lock, or plan it in check mode.

    Parameters
    ----------
    module
        Ansible module providing Git execution and check-mode state.
    spec
        Validated source selection.
    cache_dir
        Expanded shared cache root.
    cache_max_age
        Freshness in seconds, or a refresh policy with an injected wall clock.
        Integer callers use the managed host's real wall clock.

    Returns
    -------
    CachedRepository
        Immutable commit and cache convergence evidence.
    """
    policy = (
        CacheRefreshPolicy(cache_max_age)
        if isinstance(cache_max_age, int)
        else cache_max_age
    )
    repository = CachedRepository(
        module, module.get_bin_path("git", required=True), spec, cache_dir / spec.slug
    )
    prepare_cache_directory(cache_dir, check_mode=module.check_mode)
    if module.check_mode:
        exists = _validate_cache(repository)
        before = _cached_commit(repository) if exists else None
        if before and not _should_fetch(repository, before, policy):
            repository.commit = before
        else:
            repository.commit = _remote_commit(repository)
        available = (
            exists
            and repository.git(
                "cat-file", "-e", f"{repository.commit}^{{commit}}", optional=True
            )
            is not None
        )
        repository.cache_state = (
            "ready" if available else ("stale" if exists else "missing")
        )
        repository.cache_changed = not exists or before != repository.commit
        return repository
    with locks.exclusive_lock(cache_dir / "locks" / f"repo-{spec.slug}.lock"):
        if not _validate_cache(repository):
            # Publish only a complete bare cache; interrupted initialization
            # must not leave a final directory that later runs cannot reuse.
            with tempfile.TemporaryDirectory(
                prefix=f".{spec.slug}-init-", dir=cache_dir
            ) as staging:
                builder = dataclasses.replace(repository, path=Path(staging))
                builder.git("init", "--bare")
                builder.git("remote", "add", "origin", spec.url)
                builder.path.rename(repository.path)
            repository.cache_changed = True
        _refresh(repository, policy)
    return repository
