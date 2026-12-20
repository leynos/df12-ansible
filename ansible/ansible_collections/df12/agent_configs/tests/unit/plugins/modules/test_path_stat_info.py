"""Unit tests for the batched path observation module.

The tests execute the real module entry point against a small temporary tree
and pin the ``ansible.builtin.stat`` field names the verifiers compare.
"""

from __future__ import annotations

import hashlib
import os
import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import path_stat_info
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def tree(tmp_path: Path) -> dict[str, Path]:
    """Build a regular file, a script, a directory and three links."""
    real = tmp_path / "real.txt"
    real.write_text("data", encoding="utf-8")
    script = tmp_path / "run.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    script.chmod(0o750)
    directory = tmp_path / "dir"
    directory.mkdir()
    link = tmp_path / "link.txt"
    link.symlink_to(real)
    dangling = tmp_path / "dangling"
    dangling.symlink_to(tmp_path / "gone")
    return {
        "real": real,
        "script": script,
        "dir": directory,
        "link": link,
        "dangling": dangling,
        "missing": tmp_path / "missing",
    }


def _observe(paths: list[object]) -> list[dict[str, object]]:
    """Run the module and return its observations."""
    result = module_test_utils.run_module(path_stat_info, {"paths": paths})
    assert result["changed"] is False, "observation must never report a change"
    return typ.cast("list[dict[str, object]]", result["observations"])


def test_observations_follow_request_order_and_use_stat_field_names(
    tree: dict[str, Path],
) -> None:
    """Report type, mode and execute bit under the stat field names."""
    observed = _observe([
        str(tree[name]) for name in ("script", "dir", "real", "missing")
    ])

    assert [entry["exists"] for entry in observed] == [True, True, True, False], (
        "existence per path"
    )
    script, directory, real, missing = observed
    assert script["isreg"] is True, "a script is a regular file"
    assert script["mode"] == "0750", "mode is a four-digit octal string"
    assert script["xusr"] is True, "owner execute bit"
    assert directory["isdir"] is True, "a directory is reported as one"
    assert real["size"] == 4, "size in bytes"
    assert real["islnk"] is False, "a regular file is not a link"
    assert set(missing) == {"path", "exists"}, "a missing path carries only its name"


def test_links_are_described_not_followed_by_default(tree: dict[str, Path]) -> None:
    """Describe a symbolic link itself, and keep a dangling one visible."""
    link, dangling = _observe([str(tree["link"]), str(tree["dangling"])])

    assert link["islnk"] is True, "a link is reported as a link"
    assert link["isreg"] is False, "the link is not the file it points to"
    assert link["lnk_target"] == str(tree["real"]), "raw link text"
    assert link["lnk_source"] == str(tree["real"].resolve()), "resolved target"
    assert dangling["exists"] is True, "a dangling link still exists unfollowed"
    assert dangling["islnk"] is True, "a dangling link is a link"


def test_follow_traverses_links_and_reports_dangling_links_as_absent(
    tree: dict[str, Path],
) -> None:
    """Follow a link to its file; a dangling followed link does not exist."""
    link, dangling = _observe([
        {"path": str(tree["link"]), "follow": True},
        {"path": str(tree["dangling"]), "follow": True},
    ])

    assert link["isreg"] is True, "following reaches the regular file"
    assert link["islnk"] is True, "the path itself is still a link"
    assert dangling["exists"] is False, "stat semantics: dangling means absent"
    assert dangling["islnk"] is True, "but the link is still named"


@pytest.mark.parametrize(
    ("paths", "message"),
    [
        (["relative/path"], "paths[0] must be absolute"),
        ([""], "paths[0].path must be a non-empty string"),
        ([{"path": "/srv", "follow": "yes"}], "paths[0].follow must be a boolean"),
        ([{"path": "/srv", "extra": 1}], "paths[0] must be a string or a mapping"),
        ([42], "paths[0] must be a string or a mapping"),
    ],
)
def test_malformed_requests_fail_before_observing(
    paths: list[object], message: str
) -> None:
    """Name the offending entry and fail the run."""
    module_test_utils.set_module_args({"paths": paths})

    with pytest.raises(module_test_utils.AnsibleFailJsonError) as exc:
        path_stat_info.main()

    assert message in exc.value.args[0]["msg"], "the failure names the entry"


def _observe_with(paths: list[object], **options: object) -> list[dict[str, object]]:
    """Run the module with extra options and return its observations."""
    result = module_test_utils.run_module(path_stat_info, {"paths": paths, **options})
    return typ.cast("list[dict[str, object]]", result["observations"])


def test_default_observation_omits_detail_and_checksum(tree: dict[str, Path]) -> None:
    """Add nothing beyond the type, mode and size unless asked."""
    (entry,) = _observe([str(tree["real"])])

    assert not {"inode", "mtime_ns", "checksum"} & set(entry), (
        "detail and checksum fields must be opt-in"
    )


def test_detail_reports_identity_but_never_atime(tree: dict[str, Path]) -> None:
    """Report the fields a change would move, and not the access time."""
    (entry,) = _observe_with([str(tree["real"])], detail=True)

    info = tree["real"].stat()
    assert entry["inode"] == info.st_ino, "the inode is reported"
    assert entry["mtime_ns"] == info.st_mtime_ns, "the modification time is reported"
    assert entry["uid"] == info.st_uid, "the owner is reported"
    assert "atime" not in entry, "a read may update atime, so it is never reported"


def test_detail_changes_when_the_file_is_rewritten(tree: dict[str, Path]) -> None:
    """Show a rewrite through the checksum even when the size is unchanged."""
    before = _observe_with([str(tree["real"])], detail=True, checksum=True)
    tree["real"].write_text("DATA", encoding="utf-8")

    after = _observe_with([str(tree["real"])], detail=True, checksum=True)

    assert before[0]["size"] == after[0]["size"], "the size alone cannot tell"
    assert before[0]["checksum"] != after[0]["checksum"], "the checksum differs"
    assert before != after, "the two observations must compare unequal"


def test_checksum_covers_regular_files_only(tree: dict[str, Path]) -> None:
    """Skip directories and missing paths when checksumming."""
    observed = _observe_with(
        [str(tree["dir"]), str(tree["missing"]), str(tree["real"])], checksum=True
    )

    assert ["checksum" in entry for entry in observed] == [False, False, True], (
        "only the regular file has a checksum"
    )


def test_repeated_observation_of_an_untouched_path_is_equal(
    tree: dict[str, Path],
) -> None:
    """Make an unchanged path compare equal, which the dry-run checks rely on."""
    first = _observe_with([str(tree["script"])], detail=True, checksum=True)
    second = _observe_with([str(tree["script"])], detail=True, checksum=True)

    assert first == second, "an untouched path must observe identically twice"


def test_check_mode_observes_like_a_normal_run(tree: dict[str, Path]) -> None:
    """Report the same observations in check mode and never a change."""
    result = module_test_utils.run_module(
        path_stat_info,
        {"_ansible_check_mode": True, "paths": [str(tree["real"])]},
    )

    assert result["changed"] is False, "observing is never a change"
    assert result["observations"][0]["exists"] is True, "the file is observed"


def test_filesystem_error_fails_the_run(
    tree: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail, naming the error, when a path cannot be examined at all."""

    def deny(_self: object, *args: object, **kwargs: object) -> object:
        """Refuse to examine any path."""
        message = "permission denied"
        raise PermissionError(message)

    monkeypatch.setattr(type(tree["real"]), "lstat", deny)
    module_test_utils.set_module_args({"paths": [str(tree["real"])]})

    with pytest.raises(module_test_utils.AnsibleFailJsonError) as exc:
        path_stat_info.main()

    assert "Path observation failed" in exc.value.args[0]["msg"], "the error is named"


def test_invalid_later_entry_observes_nothing(
    tree: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Validate the whole vector before examining the first path."""
    observed: list[object] = []
    monkeypatch.setattr(
        path_stat_info, "observe", lambda *args, **kwargs: observed.append(args)
    )
    module_test_utils.set_module_args({"paths": [str(tree["real"]), "relative"]})

    with pytest.raises(module_test_utils.AnsibleFailJsonError):
        path_stat_info.main()

    assert not observed, "no path was examined before validation finished"


def test_detail_reports_every_documented_field(tree: dict[str, Path]) -> None:
    """Report gid and ctime_ns alongside the other identity fields."""
    (entry,) = _observe_with([str(tree["real"])], detail=True)

    info = tree["real"].stat()
    assert entry["gid"] == info.st_gid, "the owning group is reported"
    assert entry["ctime_ns"] == info.st_ctime_ns, "the status-change time is reported"


def test_metadata_change_alone_shows_in_the_detail_observation(
    tree: dict[str, Path],
) -> None:
    """Show a mode change through detail, with no checksum requested."""
    before = _observe_with([str(tree["real"])], detail=True)
    tree["real"].chmod(0o600)

    after = _observe_with([str(tree["real"])], detail=True)

    assert before != after, "a chmod must make the observations differ"
    assert "checksum" not in after[0], "no checksum was requested"


def test_checksum_matches_a_known_sha1(tree: dict[str, Path]) -> None:
    """Report the SHA-1 that `sha1sum` gives for the file's bytes."""
    (entry,) = _observe_with([str(tree["real"])], checksum=True)

    assert (
        entry["checksum"] == hashlib.sha1(b"data", usedforsecurity=False).hexdigest()
    ), "the checksum must be the SHA-1 of the content"


def test_checksum_covers_a_file_larger_than_one_read_chunk(tmp_path: Path) -> None:
    """Hash a multi-chunk file in full, not just its first chunk."""
    big = tmp_path / "big.bin"
    content = os.urandom(path_stat_info._CHUNK * 2 + 17)
    big.write_bytes(content)

    (entry,) = _observe_with([str(big)], checksum=True)

    assert (
        entry["checksum"] == hashlib.sha1(content, usedforsecurity=False).hexdigest()
    ), "the whole file must be hashed across chunk boundaries"


@given(st.binary(max_size=200), st.integers(min_value=1, max_value=64))
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture], max_examples=40)
def test_checksum_equals_sha1_for_any_content_and_chunk_size(
    tmp_path: Path, content: bytes, chunk: int
) -> None:
    """Match hashlib for arbitrary bytes read in chunks of any size."""
    target = tmp_path / "prop.bin"
    target.write_bytes(content)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(path_stat_info, "_CHUNK", chunk)
        digest = path_stat_info.file_checksum(target)

    assert digest == hashlib.sha1(content, usedforsecurity=False).hexdigest(), (
        "chunked hashing must equal one-shot hashing"
    )


def test_check_mode_matches_a_normal_run_with_every_option(
    tree: dict[str, Path],
) -> None:
    """Return identical observations in check mode with detail and checksum on."""
    args = {
        "paths": [str(tree["real"]), str(tree["dir"])],
        "detail": True,
        "checksum": True,
    }

    normal = module_test_utils.run_module(path_stat_info, dict(args))
    checked = module_test_utils.run_module(
        path_stat_info, {"_ansible_check_mode": True, **args}
    )

    assert normal["observations"] == checked["observations"], (
        "check mode must observe exactly what a normal run observes"
    )


def test_a_timestamp_change_alone_shows_in_the_detail_observation(
    tree: dict[str, Path],
) -> None:
    """Detect a modification-time change that leaves content, size and mode alone."""
    before = _observe_with([str(tree["real"])], detail=True)
    info = tree["real"].stat()
    os.utime(tree["real"], ns=(info.st_atime_ns, info.st_mtime_ns + 5_000_000_000))

    after = _observe_with([str(tree["real"])], detail=True)

    assert after[0]["mtime_ns"] == before[0]["mtime_ns"] + 5_000_000_000, (
        "the modification time must move by the requested amount"
    )
    assert (after[0]["mode"], after[0]["size"]) == (
        before[0]["mode"],
        before[0]["size"],
    ), "only the timestamp changed"
    assert "checksum" not in after[0], "no checksum was requested"
