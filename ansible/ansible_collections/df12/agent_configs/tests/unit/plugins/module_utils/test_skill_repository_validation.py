"""Validate cached invalid sources through the complete publication boundary."""

from __future__ import annotations

import json
import shutil
import string
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_cache,
    skill_repo_errors,
    skill_repo_sources,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_pack_publish import (
    manage_skill_repository_packs,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    GitModule,
    commit,
    git,
    snapshot,
    upstream,
)
from hypothesis import given
from hypothesis import strategies as st


@pytest.mark.parametrize("scheme", ["HTTP", "HTTPS", "SSH"])
def test_reject_redacts_uppercase_url_schemes(scheme: str) -> None:
    """The reporting boundary strips userinfo from each supported URL scheme."""
    message = f"Cannot read {scheme}://operator:private-value@example.test/repo.git"
    with pytest.raises(
        skill_repo_errors.SkillRepositoryError, match="Cannot read"
    ) as error:
        skill_repo_errors.reject(message)
    assert str(error.value) == f"Cannot read {scheme}://example.test/repo.git", (
        "Reporting must preserve context and URL spelling without exposing userinfo."
    )


@pytest.mark.parametrize("state", ["present", "absent"])
@pytest.mark.parametrize("check_mode", [False, True])
def test_duplicate_manifest_owners_rejected_before_release(
    tmp_path: Path, state: str, check_mode: bool
) -> None:
    """Corrupt owner sets fail cleanly without changing installed packs."""
    url = upstream(tmp_path / "source")
    root = tmp_path / "installed"
    module = GitModule()
    manage_skill_repository_packs(module, str(root), "codex", repositories=[url])
    manifest = root / ".agent-skills-git.json"
    document = json.loads(manifest.read_text(encoding="utf-8"))
    document["packs"]["demo"]["owners"].append("codex")
    manifest.write_text(json.dumps(document), encoding="utf-8")
    before = snapshot(root)
    module.check_mode = check_mode
    with pytest.raises(ValueError, match="Invalid skill ownership manifest owners"):
        manage_skill_repository_packs(
            module, str(root), "codex", repositories=[], state=state
        )
    assert snapshot(root) == before, (
        "Malformed owner sets must preserve pack contents and ownership metadata."
    )


@pytest.mark.parametrize("check_mode", [False, True])
def test_external_root_symlink_reports_actionable_paths(
    tmp_path: Path, check_mode: bool
) -> None:
    """Reject an external native-root link with paths and a remedy."""
    parent = tmp_path / "native"
    parent.mkdir()
    target = tmp_path / "dotfiles" / "skills"
    target.mkdir(parents=True)
    root = parent / "skills"
    root.symlink_to(target, target_is_directory=True)
    module = GitModule(check_mode=check_mode)
    with pytest.raises(
        ValueError, match=r"^Skills root .*not strictly inside"
    ) as failure:
        manage_skill_repository_packs(module, str(root), "codex", repositories=[])
    assert str(failure.value) == (
        f"Skills root {root} resolves to {target}, not strictly inside {parent}; "
        "pass the real directory as an explicit path"
    ), "The rejection should identify the root, target, boundary, and remedy."
    assert root.is_symlink() and not list(target.iterdir()), (
        "Rejecting an external root must preserve the link and target contents."
    )


def _both_roots(source: Path) -> None:
    """Commit a second root with its own valid pack."""
    pack = source / "skill/second"
    pack.mkdir(parents=True)
    (pack / "SKILL.md").write_text("Second pack\n", encoding="utf-8")
    commit(source)


def _neither_root(source: Path) -> None:
    """Keep a valid Git history without either supported root."""
    shutil.rmtree(source / "skills")
    (source / "README.md").write_text("No packs\n", encoding="utf-8")
    commit(source)


def _zero_packs(source: Path) -> None:
    """Leave supporting files in a child that lacks its skill marker."""
    (source / "skills/demo/SKILL.md").unlink()
    commit(source)


def _escaping_link(source: Path) -> None:
    """Commit a supporting link pointing outside its pack."""
    (source / "skills/demo/escape").symlink_to("../../outside")
    commit(source)


def _cyclic_links(source: Path) -> None:
    """Commit two links that cannot resolve to a pack-internal target."""
    (source / "skills/demo/first").symlink_to("second")
    (source / "skills/demo/second").symlink_to("first")
    commit(source)


def _gitlink(source: Path) -> None:
    """Commit a gitlink directly from the index without a submodule checkout."""
    object_id = git(source, "rev-parse", "HEAD")
    git(
        source,
        "update-index",
        "--add",
        "--cacheinfo",
        f"160000,{object_id},skills/demo/linked",
    )
    git(source, "commit", "-m", "Gitlink fixture")


_MUTATIONS = {
    "both": _both_roots,
    "neither": _neither_root,
    "zero": _zero_packs,
    "escaping": _escaping_link,
    "cyclic": _cyclic_links,
    "gitlink": _gitlink,
}


def _invalid_sources(tmp_path: Path, case: str) -> list:
    """Build the requested invalid committed layout or cross-source selection.

    Returns
    -------
    list
        URLs or selection mappings that fail publication validation.
    """
    source = tmp_path / "source"
    url = upstream(source)
    if case in _MUTATIONS:
        _MUTATIONS[case](source)
        return [url]
    if case == "include":
        return [{"url": url, "include": ["unknown"]}]
    return [url, upstream(tmp_path / "duplicate")]


@pytest.mark.parametrize("case", [*_MUTATIONS, "include", "duplicate"])
@pytest.mark.parametrize("check_mode", [False, True])
def test_invalid_cached_sources_preserve_existing_destinations(
    tmp_path: Path, case: str, check_mode: bool
) -> None:
    """Warm check mode validates every invalid layout without touching installed data."""
    repositories = _invalid_sources(tmp_path, case)
    cache = tmp_path / "cache"
    module = GitModule()
    for spec in skill_repo_sources.normalize_repositories(repositories):
        skill_repo_cache.resolve_repository(module, spec, cache, 300)
    root = tmp_path / "installed"
    (root / "operator").mkdir(parents=True)
    (root / "operator/SKILL.md").write_text("Operator-owned\n", encoding="utf-8")
    before_root = snapshot(root)
    before_cache = snapshot(cache)
    module.check_mode = check_mode
    with pytest.raises(ValueError, match=r"."):
        manage_skill_repository_packs(
            module,
            str(root),
            "codex",
            repositories=repositories,
            cache_dir=str(cache),
            cache_max_age=300,
        )
    assert snapshot(root) == before_root, (
        "Invalid source layouts should leave installed operator files unchanged."
    )
    assert not (root / ".agent-skills-git.json").exists(), (
        "Validation failure should not create an ownership manifest."
    )
    if check_mode:
        assert snapshot(cache) == before_cache, (
            "Check mode should leave all cache files and metadata unchanged."
        )


@pytest.mark.parametrize("collision", ["origin", "non-bare"])
@pytest.mark.parametrize("check_mode", [False, True])
def test_invalid_cache_is_rejected_before_publication(
    tmp_path: Path, collision: str, check_mode: bool
) -> None:
    """Neither collision mode publishes or alters the invalid existing cache."""
    url = upstream(tmp_path / "source")
    spec = skill_repo_sources.normalize_repositories([url])[0]
    cache = tmp_path / "cache"
    module = GitModule()
    repository = skill_repo_cache.resolve_repository(module, spec, cache, 300)
    if collision == "origin":
        git(repository.path, "remote", "set-url", "origin", "https://other.test/source")
    else:
        shutil.rmtree(repository.path)
        repository.path.mkdir()
        (repository.path / "operator-file").write_text("Preserve\n", encoding="utf-8")
    before = snapshot(cache)
    root = tmp_path / "installed"
    module.check_mode = check_mode
    with pytest.raises(ValueError, match=r"collision|Non-bare"):
        manage_skill_repository_packs(
            module,
            str(root),
            "codex",
            repositories=[url],
            cache_dir=str(cache),
            cache_max_age=300,
        )
    assert not root.exists(), (
        "An invalid cache should fail before creating the destination."
    )
    assert snapshot(cache) == before, (
        "Cache collision rejection should preserve the existing cache contents."
    )


@given(
    host=st.text(alphabet=string.ascii_lowercase, min_size=1, max_size=12),
    name=st.text(
        alphabet=string.ascii_lowercase + string.digits + "_-", min_size=1, max_size=20
    ),
    decoration=st.tuples(
        st.sampled_from(["http", "https"]),
        st.booleans(),
        st.sampled_from(["", ".git", ".git/", "/"]),
    ),
)
def test_url_identity_is_idempotent_and_credential_free(
    host: str, name: str, decoration: tuple[str, bool, str]
) -> None:
    """Equivalent URL spellings retain one stable identity without userinfo."""
    scheme, credentials, suffix = decoration
    authority = (
        f"user:secret@{host.upper()}.test" if credentials else f"{host.upper()}.test"
    )
    decorated = f" {scheme.upper()}://{authority}/team/{name}{suffix} "
    expected = f"{scheme}://{host}.test/team/{name}"
    canonical = skill_repo_sources.normalize_repository_url(decorated)
    assert canonical == expected, (
        "Canonical identity must exclude transport decoration."
    )
    assert skill_repo_sources.normalize_repository_url(canonical) == canonical, (
        "Normalizing an already canonical identity must preserve it."
    )
    assert "@" not in canonical, (
        "Public repository identities must never contain credential userinfo."
    )


@given(
    name=st.text(
        alphabet=string.ascii_lowercase + string.digits + "_-", min_size=1, max_size=20
    ),
    reverse=st.booleans(),
    conflict=st.sampled_from(["version", "include", "refresh"]),
)
def test_equivalent_selections_deduplicate_in_source_order_and_reject_conflicts(
    name: str, reverse: bool, conflict: str
) -> None:
    """Canonical aliases conserve source order while differing policies conflict."""
    canonical = f"https://example.test/{name}"
    alias = f"HTTPS://user:secret@EXAMPLE.test/{name}.git/"
    other = f"https://example.test/{name}-other"
    ordered = [other, canonical, alias] if reverse else [canonical, other, alias]
    selections = skill_repo_sources.normalize_repositories(ordered)
    assert [selection.url for selection in selections] == (
        [other, canonical] if reverse else [canonical, other]
    ), "Duplicate aliases must not move a source from its first caller position."
    assert len({selection.slug for selection in selections}) == 2, (
        "Distinct canonical URLs must retain distinct repository cache identities."
    )
    changed = {"version": "main", "include": ["demo"], "refresh": "missing"}[conflict]
    with pytest.raises(ValueError, match="Conflicting selections or versions"):
        skill_repo_sources.normalize_repositories([
            canonical,
            {"url": alias, conflict: changed},
        ])


@pytest.mark.parametrize(
    ("first", "later"),
    [
        (
            "https://user:token@example.test/team/repo.git",
            "https://example.test/team/repo",
        ),
        (
            "https://example.test/team/repo",
            "https://user:token@example.test/team/repo.git",
        ),
        (
            "https://first:one@example.test/team/repo.git",
            "https://second:two@example.test/team/repo/",
        ),
    ],
)
def test_equivalent_aliases_preserve_the_first_transport(
    first: str, later: str
) -> None:
    """Deduplication retains the first caller's explicit transport credentials."""
    selections = skill_repo_sources.normalize_repositories([first, later])
    assert len(selections) == 1, "Equivalent aliases must select one repository."
    assert selections[0].url == "https://example.test/team/repo", (
        "The public identity must remain canonical and credential-free."
    )
    assert selections[0].transport == first, (
        "Later equivalent aliases must not replace the first transport."
    )
