"""Verify stable source identity, cache sharing, and ref refresh policies."""

from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_cache import (
    CacheRefreshPolicy,
    resolve_repository,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_sources import (
    RepositorySpec,
    normalize_repositories,
    normalize_repository_url,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    GitModule,
    commit,
    git,
    upstream,
)


def test_normalization_strips_credentials_and_distinguishes_origins() -> None:
    """Same basenames from different hosts retain different stable identities."""
    canonical = normalize_repository_url(
        " HTTPS://user:secret@EXAMPLE.test/team/demo.git/ "
    )
    assert canonical == "https://example.test/team/demo", (
        "Canonicalization should remove credentials and normalize the host and path."
    )
    first = RepositorySpec(canonical, "main", None, "always")
    other = RepositorySpec("https://other.test/team/demo", "main", None, "always")
    assert first.slug.startswith("demo-"), (
        "The cache slug should begin with the repository basename."
    )
    assert first.slug != other.slug, (
        "Different origins with the same basename need distinct cache slugs."
    )


@pytest.mark.parametrize("check_mode", [False, True])
def test_transport_preserves_repository_path_with_git_suffix(
    tmp_path: Path, check_mode: bool
) -> None:
    """Canonical slugs retain the exact transport path of real .git repositories."""
    source = tmp_path / "physical.git"
    url = upstream(source)
    spec = normalize_repositories([url])[0]
    module = GitModule(check_mode=check_mode)
    cache = tmp_path / "cache"
    repository = resolve_repository(module, spec, cache, 0)
    assert repository.commit == git(source, "rev-parse", "HEAD"), (
        "The fetched cache should resolve the upstream repository commit."
    )
    assert repository.spec.url == source.with_suffix("").as_uri(), (
        "The canonical source identity should omit the transport-only .git suffix."
    )
    transport_commands = [
        command
        for command in module.commands
        if "fetch" in command or "ls-remote" in command
    ]
    assert all(url in command for command in transport_commands), (
        "Fetch and ls-remote must use the original repository transport URL."
    )
    if check_mode:
        assert not cache.exists(), "Check mode should not create the repository cache."
    else:
        assert not (repository.path / "FETCH_HEAD").exists(), (
            "Fetching should not persist a FETCH_HEAD file."
        )
        assert git(repository.path, "config", "remote.origin.url") == spec.url, (
            "The bare-cache origin should use the credential-free canonical URL."
        )


@pytest.mark.parametrize("check_mode", [False, True])
def test_canonical_origin_preserves_a_remaining_git_suffix(
    tmp_path: Path, check_mode: bool
) -> None:
    """A literal repository suffix must not be stripped twice on cache reuse."""
    source = tmp_path / "source.git.git"
    spec = normalize_repositories([upstream(source)])[0]
    module = GitModule()
    cache = tmp_path / "cache"
    first = resolve_repository(module, spec, cache, 300)
    module.check_mode = check_mode
    repeated = resolve_repository(module, spec, cache, 300)
    assert spec.url.endswith("source.git"), "Only the transport suffix is normalized"
    assert repeated.path == first.path, "The same URL must reuse its bare cache"
    assert repeated.commit == first.commit, "Cached source identity must remain stable"
    assert not repeated.fetched, "A fresh ref must not fetch again"
    assert not repeated.cache_changed, "Unchanged reuse must not report a cache change"


def test_git_metadata_url_has_a_stable_canonical_identity(tmp_path: Path) -> None:
    """Repository and metadata-directory URLs reuse one stable bare cache."""
    source = tmp_path / "source"
    url = upstream(source)
    metadata_url = (source / ".git").as_uri()
    metadata = normalize_repositories([metadata_url])[0]
    ordinary = normalize_repositories([url])[0]
    assert metadata.url == ordinary.url, (
        "A Git metadata URL and its repository URL should share one identity."
    )
    assert normalize_repository_url(metadata.url) == metadata.url, (
        "Normalizing the canonical URL again should be idempotent."
    )
    assert metadata.slug == ordinary.slug, (
        "Equivalent repository URLs should derive the same cache slug."
    )
    module = GitModule()
    cache = tmp_path / "cache"
    first = resolve_repository(module, metadata, cache, 300)
    repeated = resolve_repository(module, ordinary, cache, 300)
    assert repeated.path == first.path, (
        "Equivalent URLs should reuse the existing bare-cache path."
    )
    assert repeated.commit == first.commit, (
        "Cache reuse should resolve the same commit."
    )
    assert repeated.cache_changed is False, (
        "Reusing a fresh cache should not report a cache change."
    )
    assert repeated.fetched is False, "Reusing a fresh cache should not fetch again."


@pytest.mark.parametrize(
    "entries",
    [
        [""],
        [{"url": "file:///x", "unknown": True}],
        [{"url": "file:///x", "version": 1}],
        [{"url": "file:///x", "include": "demo"}],
        [{"url": "file:///x", "refresh": "never"}],
        [{"url": "file:///x", "refresh": ["always"]}],
        [{"url": "file:///x", "refresh": {"policy": "always"}}],
        [
            {"url": "file:///x", "version": "main"},
            {"url": "file:///x", "version": "tag"},
        ],
    ],
)
def test_invalid_repository_options_are_rejected(entries: list) -> None:
    """Invalid selections fail validation before Git or filesystem writes."""
    with pytest.raises(ValueError, match=r"."):
        normalize_repositories(entries)


def test_cache_reuse_age_and_missing_pin(tmp_path: Path) -> None:
    """Agents share cached objects and release pins ignore later ref movement."""
    source = tmp_path / "source"
    url = upstream(source)
    git(source, "tag", "v1")
    module = GitModule()
    cache = tmp_path / "cache"
    moving = RepositorySpec(url, "main", None, "always")
    pinned = RepositorySpec(url, "v1", None, "missing")
    first = resolve_repository(module, moving, cache, 300)
    second = resolve_repository(module, moving, cache, 300)
    assert first.cache_changed and first.fetched, (
        "The first resolution should create cache state and fetch the ref."
    )
    assert not second.cache_changed and not second.fetched, (
        "A fresh second resolution should reuse the cache without a fetch."
    )
    pin = resolve_repository(module, pinned, cache, 0)
    (source / "skills/demo/SKILL.md").write_text("new\n", encoding="utf-8")
    new_commit = commit(source)
    updated = resolve_repository(module, moving, cache, 0)
    assert updated.commit == new_commit and updated.cache_changed, (
        "A moving ref should advance the cached commit and report change."
    )
    assert resolve_repository(module, pinned, cache, 0).commit == pin.commit, (
        "A pinned release ref should keep resolving its original commit."
    )
    immutable = RepositorySpec(url, new_commit, None, "always")
    assert not resolve_repository(module, immutable, cache, 0).fetched, (
        "A full commit ID already in the cache should not be fetched again."
    )
    assert len(list(cache.glob("source-*"))) == 1, (
        "One repository identity should create only one cache directory."
    )
    assert cache.stat().st_mode & 0o777 == 0o700, (
        "The shared repository cache should be private to its managed user."
    )


def test_missing_ref_reports_the_fetch_subcommand(tmp_path: Path) -> None:
    """A real failed fetch identifies the operation rather than its Git options."""
    url = upstream(tmp_path / "source")
    spec = RepositorySpec(url, "missing-release", None, "always")
    module = GitModule()

    with pytest.raises(ValueError, match=r"^Git fetch failed for .* \(exit 128\)$"):
        resolve_repository(module, spec, tmp_path / "cache", 0)


@pytest.mark.parametrize("max_age", [0, 300])
def test_future_fetch_timestamp_does_not_suppress_refresh(
    tmp_path: Path, max_age: int
) -> None:
    """Clock skew cannot make an always-refresh ref permanently fresh."""
    import json

    url = upstream(tmp_path / "source")
    spec = normalize_repositories([url])[0]
    module = GitModule()
    cache = tmp_path / "cache"
    first = resolve_repository(
        module, spec, cache, CacheRefreshPolicy(0, lambda: 1000.0)
    )
    state = first.path / "agent-skills-fetch.json"
    timestamps = json.loads(state.read_text(encoding="utf-8"))
    timestamps[spec.ref] += 3600
    state.write_text(json.dumps(timestamps), encoding="utf-8")
    repeated = resolve_repository(
        module, spec, cache, CacheRefreshPolicy(max_age, lambda: 1000.0)
    )
    assert repeated.fetched is True, (
        "A future fetch timestamp should not suppress an always-refresh fetch."
    )
    assert repeated.cache_changed is False, (
        "Fetching an unchanged remote commit should not report ref movement."
    )


def test_check_mode_honours_the_same_fetch_age_as_real_convergence(
    tmp_path: Path,
) -> None:
    """A fresh cached ref yields the same unchanged plan and actual result."""
    source = tmp_path / "source"
    url = upstream(source)
    spec = normalize_repositories([url])[0]
    module = GitModule()
    cache = tmp_path / "cache"
    first = resolve_repository(module, spec, cache, 300)
    (source / "skills/demo/SKILL.md").write_text(
        "New remote commit\n", encoding="utf-8"
    )
    commit(source)
    module.check_mode = True
    planned = resolve_repository(module, spec, cache, 300)
    assert planned.commit == first.commit, (
        "A fresh check-mode resolution should retain the cached commit."
    )
    assert planned.cache_changed is False, (
        "A fresh check-mode resolution should plan no cache change."
    )
    assert planned.cache_state == "ready", (
        "A fresh cached ref should be reported as ready."
    )
    module.check_mode = False
    actual = resolve_repository(module, spec, cache, 300)
    assert actual.commit == planned.commit, (
        "Real convergence should follow the same fresh-cache plan."
    )
    assert actual.fetched is False, (
        "Real convergence should not fetch a ref that remains fresh."
    )


def test_same_basename_repositories_have_separate_caches(tmp_path: Path) -> None:
    """Different parent URLs never alias their identically named repositories."""
    module = GitModule()
    urls = [upstream(tmp_path / parent / "same") for parent in ("a", "b")]
    resolved = [
        resolve_repository(
            module, RepositorySpec(url, "HEAD", None, "always"), tmp_path / "cache", 0
        )
        for url in urls
    ]
    assert resolved[0].path != resolved[1].path, (
        "Repositories with the same basename should have separate cache paths."
    )


@pytest.mark.parametrize("collision", ["origin", "non-bare"])
def test_cache_collisions_fail(tmp_path: Path, collision: str) -> None:
    """A mismatched origin or existing checkout cannot become a bare cache."""
    source = tmp_path / "source"
    url = upstream(source)
    spec = RepositorySpec(url, "HEAD", None, "always")
    module = GitModule()
    cache = tmp_path / "cache"
    if collision == "origin":
        repository = resolve_repository(module, spec, cache, 0)
        git(repository.path, "remote", "set-url", "origin", "https://other.test/source")
        message = "slug collision"
    else:
        cache.mkdir(mode=0o700)
        upstream(cache / spec.slug)
        message = "Non-bare"
    with pytest.raises(ValueError, match=message):
        resolve_repository(module, spec, cache, 0)


def test_check_mode_resolves_without_creating_cache(tmp_path: Path) -> None:
    """A cold check resolves the advertised commit and leaves the cache absent."""
    url = upstream(tmp_path / "source")
    spec = RepositorySpec(url, "main", None, "always")
    cache = tmp_path / "cache"
    repository = resolve_repository(GitModule(check_mode=True), spec, cache, 0)
    assert repository.commit == git(tmp_path / "source", "rev-parse", "HEAD"), (
        "Cold check mode should resolve the upstream commit without cloning."
    )
    assert repository.cache_state == "missing", (
        "An uncached check-mode repository should be reported as missing."
    )
    assert not cache.exists(), (
        "Cold check mode should leave the cache directory absent."
    )


@pytest.mark.parametrize("age", [299, 300])
def test_injected_clock_defines_the_exact_refresh_boundary(
    tmp_path: Path, age: int
) -> None:
    """The shared clock controls both saved fetch time and strict age expiry."""
    import json

    url = upstream(tmp_path / "source")
    spec = normalize_repositories([url])[0]
    module = GitModule()
    cache = tmp_path / "cache"
    first = resolve_repository(
        module, spec, cache, CacheRefreshPolicy(300, lambda: 1000.0)
    )
    state = first.path / "agent-skills-fetch.json"
    assert json.loads(state.read_text(encoding="utf-8"))[spec.ref] == pytest.approx(
        1000.0, rel=0, abs=0
    ), "The successful fetch timestamp must come from the supplied clock."
    repeated = resolve_repository(
        module, spec, cache, CacheRefreshPolicy(300, lambda: 1000.0 + age)
    )
    assert repeated.fetched is (age == 300), (
        "A ref is fresh at age 299, and expired at the exact 300-second boundary."
    )
    expected_timestamp = 1300.0 if age == 300 else 1000.0
    assert json.loads(state.read_text(encoding="utf-8"))[spec.ref] == pytest.approx(
        expected_timestamp, rel=0, abs=0
    ), "Only a successful refresh should advance the persisted clock timestamp."


@pytest.mark.parametrize("age", [299, 300])
def test_check_mode_uses_injected_age_without_mutating_the_cache(
    tmp_path: Path, age: int
) -> None:
    """Only an expired check-mode selection consults the remote using the clock."""
    source = tmp_path / "source"
    spec = normalize_repositories([upstream(source)])[0]
    module = GitModule()
    cache = tmp_path / "cache"
    first = resolve_repository(
        module, spec, cache, CacheRefreshPolicy(300, lambda: 1000.0)
    )
    (source / "skills/demo/SKILL.md").write_text(
        "New remote commit\n", encoding="utf-8"
    )
    remote = commit(source)
    state = first.path / "agent-skills-fetch.json"
    before = state.read_bytes()
    module.commands.clear()
    module.check_mode = True
    planned = resolve_repository(
        module, spec, cache, CacheRefreshPolicy(300, lambda: 1000.0 + age)
    )
    assert planned.commit == (remote if age == 300 else first.commit), (
        "A fresh plan uses its cache; an expired plan resolves the remote commit."
    )
    assert any("ls-remote" in command for command in module.commands) is (age == 300), (
        "Check mode should consult the remote only after the selected ref expires."
    )
    assert not any("fetch" in command for command in module.commands), (
        "Check mode must not fetch remote objects into the cache."
    )
    assert state.read_bytes() == before, "Planning must preserve fetch timestamps."
    assert planned.cache_state == ("stale" if age == 300 else "ready"), (
        "An uncached updated commit must remain a stale discovery plan."
    )
