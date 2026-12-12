"""Validate repository layouts and reject unsafe pack tree entries."""

import string
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_pack_discovery import (
    _resolve_link,
    discover_skill_packs,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_cache import (
    resolve_repository,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_sources import (
    RepositorySpec,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    GitModule,
    commit,
    git,
    upstream,
)
from hypothesis import given
from hypothesis import strategies as st


def _invalidate_tree(source: Path, invalid: str) -> tuple[str, ...] | None:
    """Apply one invalid source layout and return its include selection."""
    include = None
    match invalid:
        case "both":
            (source / "skill").mkdir()
            (source / "skill/README").write_text("marker", encoding="utf-8")
        case "neither":
            (source / "skills").rename(source / "elsewhere")
        case "empty":
            (source / "skills/demo/SKILL.md").unlink()
        case "include":
            include = ("missing",)
        case "escape":
            (source / "skills/demo/escape").symlink_to("../../outside")
        case "gitlink":
            oid = git(source, "rev-parse", "HEAD")
            git(
                source,
                "update-index",
                "--add",
                "--cacheinfo",
                f"160000,{oid},skills/demo/submodule",
            )
        case "hidden":
            (source / "skills/demo").rename(source / "skills/.hidden")
    return include


@pytest.mark.parametrize(
    "invalid", ["both", "neither", "empty", "include", "escape", "gitlink", "hidden"]
)
@pytest.mark.parametrize("check_mode", [False, True])
def test_invalid_cached_layouts_fail_without_destination_writes(
    tmp_path: Path, invalid: str, check_mode: bool
) -> None:
    """All locally readable invalid tree contracts fail in normal and check mode."""
    source = tmp_path / "source"
    url = upstream(source)
    include = None
    include = _invalidate_tree(source, invalid)
    if invalid not in {"include", "gitlink"}:
        commit(source)
    elif invalid == "gitlink":
        git(source, "commit", "-m", "Gitlink fixture")
    module = GitModule()
    spec = RepositorySpec(url, "HEAD", include, "missing")
    repository = resolve_repository(module, spec, tmp_path / "cache", 0)
    module.check_mode = check_mode
    with pytest.raises(ValueError, match=r"."):
        discover_skill_packs(repository)
    assert not (tmp_path / "destination").exists(), (
        "Invalid cached layouts should not create a destination."
    )


def test_include_reports_nonpack_children_and_preserves_internal_links(
    tmp_path: Path,
) -> None:
    """Selected packs preserve safe links and report ignored source children."""
    source = tmp_path / "source"
    url = upstream(source)
    (source / "skills/notes").mkdir()
    (source / "skills/notes/README").write_text("not a pack", encoding="utf-8")
    (source / "skills/demo/link").symlink_to("scripts/run")
    commit(source)
    spec = RepositorySpec(url, "HEAD", ("demo",), "always")
    repository = resolve_repository(GitModule(), spec, tmp_path / "cache", 0)
    packs, ignored = discover_skill_packs(repository)
    assert [pack.name for pack in packs] == ["demo"], (
        "Discovery should return only the selected skill pack."
    )
    assert packs[0].files["link"].mode == "120000", (
        "Discovery should preserve the safe link's Git symlink mode."
    )
    assert ignored == [f"{url}:skills/notes"], (
        "Discovery should report the non-pack child as ignored."
    )


@pytest.mark.parametrize("target", ["alias/../outside", "cycle"])
def test_composed_escape_and_cycles_are_rejected(tmp_path: Path, target: str) -> None:
    """Symlinks resolve before parent components, preventing a lexical escape."""
    source = tmp_path / "source"
    url = upstream(source)
    (source / "skills/demo/alias").symlink_to(".")
    (source / "skills/demo/cycle").symlink_to(target)
    commit(source)
    repository = resolve_repository(
        GitModule(), RepositorySpec(url, "HEAD", None, "always"), tmp_path / "cache", 0
    )
    with pytest.raises(ValueError, match=r"Escaping|Cyclic"):
        discover_skill_packs(repository)


@given(
    parents=st.lists(
        st.text(alphabet=string.ascii_lowercase, min_size=1, max_size=8),
        min_size=0,
        max_size=8,
    ),
    upward=st.integers(min_value=0, max_value=9),
)
def test_generated_symlinks_cannot_traverse_above_the_pack(
    parents: list[str], upward: int
) -> None:
    """Relative links permit exactly their parent depth and reject further ascent."""
    link = "/".join([*parents, "alias"])
    links = {link: "../" * upward + "target"}
    if upward > len(parents):
        with pytest.raises(ValueError, match="Escaping skill pack symlink"):
            _resolve_link(link, links)
    else:
        expected = "/".join([*parents[: len(parents) - upward], "target"])
        assert _resolve_link(link, links) == expected, (
            "A confined target must resolve beneath the remaining parent components."
        )


@pytest.mark.parametrize("root", ["skill", "skills"])
@pytest.mark.parametrize("sibling_kind", ["file", "symlink"])
@pytest.mark.parametrize("check_mode", [False, True])
def test_root_discovery_counts_only_directories(
    tmp_path: Path, root: str, sibling_kind: str, check_mode: bool
) -> None:
    """A sibling file or compatibility link does not make one tree ambiguous."""
    source = tmp_path / "source"
    url = upstream(source, root=root)
    sibling = source / ({"skill", "skills"} - {root}).pop()
    if sibling_kind == "symlink":
        sibling.symlink_to(root)
    else:
        sibling.write_text("compatibility notice", encoding="utf-8")
    commit(source)
    module = GitModule()
    repository = resolve_repository(
        module, RepositorySpec(url, "HEAD", None, "missing"), tmp_path / "cache", 0
    )
    module.check_mode = check_mode
    packs, ignored = discover_skill_packs(repository)
    assert [pack.name for pack in packs] == ["demo"], (
        "Discovery must select the only Git tree without following its sibling."
    )
    assert ignored == [], "The non-directory root is outside the pack tree."
