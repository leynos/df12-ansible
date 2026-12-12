"""Test the batched uv tool link publisher.

Run it with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/packaging/tests/unit/plugins/modules/test_uv_tool_links.py
"""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.packaging.plugins.modules import uv_tool_links
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_equal,
    assert_is,
    run_module,
    set_module_args,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

PAGES = ("git-donkey.1", "git-in.1", "git-out.1")


@pytest.fixture
def source_dir(tmp_path: Path) -> Path:
    """Return a tool environment directory holding three manual pages."""
    source = tmp_path / "tool" / "man1"
    source.mkdir(parents=True)
    for page in PAGES:
        (source / page).write_text(f".TH {page}\n", encoding="utf-8")
    (source / "README").write_text("not a page\n", encoding="utf-8")
    (source / "nested.1").mkdir()
    return source


def _args(source: Path, dest: Path, **extra: object) -> dict[str, object]:
    """Build module arguments for the fixture directories."""
    return {
        "source_dir": str(source),
        "pattern": "*.1",
        "dest_dir": str(dest),
        **extra,
    }


def test_first_run_creates_the_directory_and_links_every_match(
    source_dir: Path, tmp_path: Path
) -> None:
    """Link only matching regular files into a newly created directory."""
    dest = tmp_path / "share" / "man1"

    result = run_module(uv_tool_links, _args(source_dir, dest))

    assert_is(result["changed"], True, "links were created")
    assert_is(result["created_dest_dir"], True, "the directory was created")
    assert_equal(result["linked"], sorted(PAGES), "every page is linked")
    for page in PAGES:
        assert_equal((dest / page).readlink(), source_dir / page, f"{page} target")
    assert_equal(sorted(p.name for p in dest.iterdir()), sorted(PAGES), "no extras")
    assert_equal(oct(dest.stat().st_mode & 0o777), "0o755", "directory mode")


def test_second_run_changes_nothing(source_dir: Path, tmp_path: Path) -> None:
    """Report no change when every link already points at its source."""
    dest = tmp_path / "man1"
    run_module(uv_tool_links, _args(source_dir, dest))

    result = run_module(uv_tool_links, _args(source_dir, dest))

    assert_is(result["changed"], False, "idempotent")
    assert_equal(result["unchanged"], sorted(PAGES), "all links current")
    assert_equal(result["linked"], [], "nothing relinked")


def test_operator_owned_entries_are_never_replaced(
    source_dir: Path, tmp_path: Path
) -> None:
    """Leave a regular file and a directory in the destination untouched."""
    dest = tmp_path / "man1"
    dest.mkdir()
    (dest / "git-donkey.1").write_text("operator\n", encoding="utf-8")
    (dest / "git-in.1").mkdir()

    result = run_module(uv_tool_links, _args(source_dir, dest))

    assert_equal(result["preserved"], ["git-donkey.1", "git-in.1"], "owned entries")
    assert_equal(result["linked"], ["git-out.1"], "the free name is linked")
    assert_equal(
        (dest / "git-donkey.1").read_text(encoding="utf-8"),
        "operator\n",
        "operator file kept",
    )
    assert_is((dest / "git-in.1").is_dir(), True, "operator directory kept")


def test_stale_and_dangling_links_are_repaired(
    source_dir: Path, tmp_path: Path
) -> None:
    """Replace a link that points elsewhere or nowhere."""
    dest = tmp_path / "man1"
    dest.mkdir()
    stale = tmp_path / "stale.1"
    stale.write_text("stale\n", encoding="utf-8")
    (dest / "git-in.1").symlink_to(stale)
    (dest / "git-out.1").symlink_to(tmp_path / "gone.1")

    result = run_module(uv_tool_links, _args(source_dir, dest))

    assert_equal(
        result["linked"], sorted(PAGES), "stale, dangling and absent are linked"
    )
    assert_equal((dest / "git-in.1").readlink(), source_dir / "git-in.1", "relinked")
    assert_equal(
        sorted(p.name for p in dest.iterdir()), sorted(PAGES), "no temp links left"
    )


def test_check_mode_reports_without_touching_the_filesystem(
    source_dir: Path, tmp_path: Path
) -> None:
    """Plan the directory and links in check mode and create neither."""
    dest = tmp_path / "man1"

    result = run_module(
        uv_tool_links, _args(source_dir, dest, _ansible_check_mode=True)
    )

    assert_is(result["changed"], True, "check mode reports the pending change")
    assert_equal(result["linked"], sorted(PAGES), "the plan names every page")
    assert_is(dest.exists(), False, "check mode creates nothing")


def test_missing_source_still_creates_the_destination(tmp_path: Path) -> None:
    """Match nothing when the tool ships no files, and still create the directory."""
    dest = tmp_path / "man1"

    result = run_module(uv_tool_links, _args(tmp_path / "absent", dest))

    assert_equal(result["linked"], [], "nothing to link")
    assert_is(dest.is_dir(), True, "the directory exists as before")


def test_existing_directory_mode_is_corrected(source_dir: Path, tmp_path: Path) -> None:
    """Restore the requested mode on an existing destination directory."""
    dest = tmp_path / "man1"
    dest.mkdir()
    dest.chmod(0o700)

    result = run_module(uv_tool_links, _args(source_dir, dest))

    assert_is(result["created_dest_dir"], False, "the directory existed")
    assert_equal(oct(dest.stat().st_mode & 0o777), "0o755", "mode corrected")


def test_pattern_must_not_address_other_directories(
    source_dir: Path, tmp_path: Path
) -> None:
    """Refuse a pattern that contains a path separator."""
    set_module_args(_args(source_dir, tmp_path / "man1", pattern="../*.1"))

    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_tool_links.main()

    assert "not paths" in exc.value.args[0]["msg"], "the pattern is rejected"


def test_result_never_carries_a_top_level_skipped_key(
    source_dir: Path, tmp_path: Path
) -> None:
    """Keep Ansible from reporting a task that changed links as skipped.

    Ansible reads a non-empty top-level ``skipped`` as the task status, so a
    run that both preserves an operator file and publishes a link must not
    use that name.
    """
    dest = tmp_path / "man1"
    dest.mkdir()
    (dest / "git-donkey.1").write_text("operator\n", encoding="utf-8")

    result = run_module(uv_tool_links, _args(source_dir, dest))

    assert_is(result["changed"], True, "a link was published")
    assert_equal(result["preserved"], ["git-donkey.1"], "the operator file is kept")
    assert_is("skipped" in result, False, "no key may be read as the task status")


def test_staging_never_reuses_or_removes_an_operator_name(
    source_dir: Path, tmp_path: Path
) -> None:
    """Leave a file at the old predictable staging name untouched."""
    dest = tmp_path / "man1"
    dest.mkdir()
    lookalikes = [
        dest / f".{page}.{pid}.tmp" for page in PAGES for pid in (1, 4242, 99999)
    ]
    for path in lookalikes:
        path.write_text("operator\n", encoding="utf-8")

    run_module(uv_tool_links, _args(source_dir, dest))

    for path in lookalikes:
        assert_equal(
            path.read_text(encoding="utf-8"), "operator\n", f"{path.name} kept"
        )


def test_failed_move_leaves_no_staging_entry(
    source_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Remove the staged link and its directory when the move fails."""
    dest = tmp_path / "man1"
    dest.mkdir()

    def refuse(_self: object, _target: object) -> None:
        """Fail the move into place."""
        message = "forced failure"
        raise OSError(message)

    monkeypatch.setattr(type(dest), "replace", refuse)
    set_module_args(_args(source_dir, dest))

    with pytest.raises(AnsibleFailJsonError):
        uv_tool_links.main()

    assert_equal(list(dest.iterdir()), [], "no staged link or directory remains")
