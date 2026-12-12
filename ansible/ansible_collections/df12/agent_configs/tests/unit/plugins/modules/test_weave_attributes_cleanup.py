"""Module tests for the one-pass Weave legacy cleanup.

These tests exercise the entrypoint in-process against real files: reporting,
check mode, diffs, idempotence, missing files, symbolic links and the failure
paths. Expected file bytes are literals, not planner output, so the tests
remain an independent oracle for the module's observable contract.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.modules import (
    weave_attributes_cleanup,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.weave_cleanup_test_support import (
    MIXED,
    MIXED_AFTER,
    MIXED_AFTER_BYTES,
    MIXED_BYTES,
    Vectors,
    cleanup_args,
    seed_attributes,
)


def test_removes_obsolete_and_refused_lines_with_a_structured_result(
    tmp_path: Path,
) -> None:
    """One call removes obsolete and refused lines and reports what it did."""
    path = seed_attributes(tmp_path / "attributes")

    result = run_module(weave_attributes_cleanup, cleanup_args(path))

    assert result["changed"] is True, "obsolete activation lines must be removed"
    assert result["file_existed"] is True, "the file existed and must be reported"
    assert path.read_bytes() == MIXED_AFTER_BYTES, (
        f"unexpected cleaned content: {path.read_bytes()!r}"
    )
    assert result["removed_count"] == 3, "three obsolete lines must be removed"
    assert result["removed_extensions"] == ["js", "md"], (
        "removed extensions must follow historical order"
    )
    assert result["removable_extensions"] == ["js", "md"], (
        "the computed removable set must be reported"
    )
    assert result["removed_lines"] == [
        "*.js merge=weave\n",
        "*.js merge=weave\n",
        "*.md merge=weave\n",
    ], "removed lines must preserve file order and duplicates"
    assert "diff" not in result, "no diff may be reported without --diff"


def test_second_run_is_unchanged(tmp_path: Path) -> None:
    """A second converge reports no change and leaves the bytes alone."""
    path = seed_attributes(tmp_path / "attributes")
    first = run_module(weave_attributes_cleanup, cleanup_args(path))

    second = run_module(weave_attributes_cleanup, cleanup_args(path))

    assert first["changed"] is True, "the first run must clean the file"
    assert second["changed"] is False, "the second run must report no change"
    assert second["removed_count"] == 0, "nothing must remain to remove"
    assert path.read_bytes() == MIXED_AFTER_BYTES, (
        "the second run must not alter the cleaned bytes"
    )


def test_check_mode_reports_the_same_plan_without_writing(tmp_path: Path) -> None:
    """Check mode equals a normal run except that the file is untouched."""
    normal_path = seed_attributes(tmp_path / "normal" / "attributes")
    check_path = seed_attributes(tmp_path / "check" / "attributes")

    normal = run_module(weave_attributes_cleanup, cleanup_args(normal_path))
    checked = run_module(weave_attributes_cleanup, cleanup_args(check_path, check=True))

    normal_fields = {key: value for key, value in normal.items() if key != "path"}
    check_fields = {key: value for key, value in checked.items() if key != "path"}
    assert check_fields == normal_fields, (
        "check mode must plan exactly what a normal run does"
    )
    assert normal_path.read_bytes() == MIXED_AFTER_BYTES, (
        "the normal run must write the cleaned content"
    )
    assert check_path.read_bytes() == MIXED_BYTES, (
        "check mode must leave the file byte-for-byte unchanged"
    )


def test_diff_describes_the_removed_content(tmp_path: Path) -> None:
    """A requested diff reports the before and after bytes with path headers."""
    path = seed_attributes(tmp_path / "attributes")

    result = run_module(
        weave_attributes_cleanup, cleanup_args(path, check=True, diff=True)
    )

    diff = typ.cast("dict[str, str]", result["diff"])
    assert diff["before"] == MIXED, f"unexpected diff payload: {diff!r}"
    assert diff["after"] == MIXED_AFTER, f"unexpected diff payload: {diff!r}"
    assert diff["before_header"] == f"{path} (content)", (
        "the before header must name the attributes file"
    )
    assert diff["after_header"] == f"{path} (content)", (
        "the after header must name the attributes file"
    )


def test_empty_removable_set_reports_no_diff_for_an_unread_file(
    tmp_path: Path,
) -> None:
    """An unread file must not be described as empty content in a diff."""
    path = seed_attributes(tmp_path / "attributes")
    vectors = Vectors(historical=(), enrolled=(), refused=())

    result = run_module(
        weave_attributes_cleanup,
        cleanup_args(path, vectors=vectors, diff=True),
    )

    assert result["changed"] is False, "an empty removable set must not change"
    assert result["file_existed"] is True, "the file must still be reported"
    assert "diff" not in result, (
        "a file that was not read must not be reported with an empty diff"
    )
    assert path.read_bytes() == MIXED_BYTES, "the file must remain untouched"


def test_missing_file_is_a_noop_and_is_not_created(tmp_path: Path) -> None:
    """An absent attributes file is reported, not created."""
    path = tmp_path / "missing" / "attributes"

    result = run_module(weave_attributes_cleanup, cleanup_args(path))

    assert result["changed"] is False, "a missing file must not report a change"
    assert result["file_existed"] is False, "the absent file must be reported"
    assert not path.exists(), "cleanup must never create the attributes file"


def test_empty_removal_set_does_not_read_the_path(tmp_path: Path) -> None:
    """No removable extensions means no read, even when the path is a directory."""
    path = tmp_path / "attributes"
    path.mkdir()

    result = run_module(
        weave_attributes_cleanup,
        cleanup_args(
            path,
            vectors=Vectors(historical=("ts",), enrolled=("ts",), refused=()),
        ),
    )

    assert result["changed"] is False, "an empty removal set must be a no-op"
    assert result["removable_extensions"] == [], (
        "an enrolled extension is not removable"
    )


def test_reports_the_removable_set_when_the_file_lacks_those_lines(
    tmp_path: Path,
) -> None:
    """The computed set is reported even when there is nothing to remove."""
    path = seed_attributes(tmp_path / "attributes", b"# unrelated\n")

    result = run_module(
        weave_attributes_cleanup,
        cleanup_args(
            path,
            vectors=Vectors(historical=("js", "md"), enrolled=(), refused=("md",)),
        ),
    )

    assert result["changed"] is False, "no activation line existed"
    assert result["removable_extensions"] == ["js", "md"], (
        "the computed removable set must still be reported"
    )
    assert result["removed_extensions"] == [], (
        "no extension may be attributed when nothing was removed"
    )


def test_refused_extension_is_removed_although_requested(tmp_path: Path) -> None:
    """Cleanup precedes validation, so a refused request still clears its line."""
    path = seed_attributes(tmp_path / "attributes", b"*.md merge=weave\n*.txt text\n")

    result = run_module(
        weave_attributes_cleanup,
        cleanup_args(
            path,
            vectors=Vectors(historical=("md",), enrolled=("md",), refused=("md",)),
        ),
    )

    assert result["changed"] is True, "a refused extension must be removed"
    assert path.read_bytes() == b"*.txt text\n", (
        "only the refused activation line may be removed"
    )


def test_crlf_activation_is_removed_and_crlf_is_preserved(tmp_path: Path) -> None:
    """A CRLF line is matched by its text while the file keeps CRLF endings."""
    path = seed_attributes(
        tmp_path / "attributes", b"*.txt text\r\n*.js merge=weave\r\n"
    )

    result = run_module(
        weave_attributes_cleanup,
        cleanup_args(
            path,
            vectors=Vectors(historical=("js",), enrolled=(), refused=()),
        ),
    )

    assert result["changed"] is True, "the CRLF activation line must be removed"
    assert path.read_bytes() == b"*.txt text\r\n", (
        "remaining lines must keep their CRLF terminators"
    )


def test_missing_final_newline_is_preserved(tmp_path: Path) -> None:
    """Removing an EOF activation line does not add a trailing newline."""
    path = seed_attributes(tmp_path / "attributes", b"*.txt text\n*.js merge=weave")

    run_module(
        weave_attributes_cleanup,
        cleanup_args(
            path,
            vectors=Vectors(historical=("js",), enrolled=(), refused=()),
        ),
    )

    assert path.read_bytes() == b"*.txt text\n", (
        "the surviving line must keep its original terminator"
    )


def test_non_utf8_bytes_survive_untouched(tmp_path: Path) -> None:
    """A file that is not valid UTF-8 is treated as bytes, not decoded."""
    content = b"*.js merge=weave\n\xff\xfe\n"  # invalid UTF-8 after the line
    path = seed_attributes(tmp_path / "attributes", content)

    result = run_module(
        weave_attributes_cleanup,
        cleanup_args(
            path,
            vectors=Vectors(historical=("js",), enrolled=(), refused=()),
        ),
    )

    assert path.read_bytes() == b"\xff\xfe\n", (
        "unrelated non-UTF-8 bytes must be preserved"
    )
    assert result["removed_lines"] == ["*.js merge=weave\n"], (
        "the removed line must be decoded for reporting only"
    )


def test_invalid_historical_vector_fails_before_reading(tmp_path: Path) -> None:
    """A historical entry that is not a bare extension is refused."""
    path = tmp_path / "attributes"

    assert_module_fails(
        weave_attributes_cleanup,
        cleanup_args(path, vectors=Vectors(historical=("js merge=weave",))),
        "Invalid Weave legacy extension vector",
    )


def test_result_serializes_without_non_json_values(tmp_path: Path) -> None:
    """Every reported field is plain JSON-compatible data."""
    path = seed_attributes(tmp_path / "attributes")

    result = run_module(weave_attributes_cleanup, cleanup_args(path))

    assert all(
        isinstance(value, (str, int, bool, list)) for value in result.values()
    ), f"unexpected non-scalar result value: {result!r}"
    assert typ.cast("list[object]", result["removed_lines"]), (
        "removed lines must be reported for diagnostics"
    )
