"""Test the batched uv tool receipt reader.

Run it with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/packaging/tests/unit/plugins/modules/test_uv_tool_receipt_info.py
"""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.packaging.plugins.modules import uv_tool_receipt_info
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_equal,
    assert_is,
    run_module,
    set_module_args,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


def _receipt(tool_dir: Path, name: str, text: bytes) -> None:
    """Write one tool's receipt."""
    (tool_dir / name).mkdir(parents=True)
    (tool_dir / name / "uv-receipt.toml").write_bytes(text)


def test_reports_present_and_missing_receipts_in_request_order(
    tmp_path: Path,
) -> None:
    """Return content for installed tools and exists=false for the rest."""
    _receipt(tmp_path, "lading", b'git = "https://example.invalid/lading"\n')
    (tmp_path / "nixie").mkdir()

    result = run_module(
        uv_tool_receipt_info,
        {"tool_dir": str(tmp_path), "tools": ["nixie", "lading", "absent"]},
    )

    assert_is(result["changed"], False, "the module only reads")
    assert_equal(
        result["receipts"],
        [
            {"name": "nixie", "exists": False, "content": ""},
            {
                "name": "lading",
                "exists": True,
                "content": 'git = "https://example.invalid/lading"\n',
            },
            {"name": "absent", "exists": False, "content": ""},
        ],
        "one observation per requested tool",
    )


def test_missing_tool_directory_is_not_a_failure(tmp_path: Path) -> None:
    """Treat an absent uv tool directory as having no receipts."""
    result = run_module(
        uv_tool_receipt_info,
        {"tool_dir": str(tmp_path / "missing"), "tools": ["lading"]},
    )

    assert_equal(
        [entry["exists"] for entry in result["receipts"]], [False], "nothing to read"
    )


def test_undecodable_bytes_are_replaced_not_fatal(tmp_path: Path) -> None:
    """Return receipt text even when it holds bytes that are not UTF-8."""
    _receipt(tmp_path, "odd", b"name = \xff\n")

    result = run_module(
        uv_tool_receipt_info, {"tool_dir": str(tmp_path), "tools": ["odd"]}
    )

    assert_equal(result["receipts"][0]["content"], "name = �\n", "bad byte replaced")


def test_unreadable_receipt_fails_rather_than_reading_as_missing(
    tmp_path: Path,
) -> None:
    """Fail when the receipt path is a directory, never report it missing."""
    (tmp_path / "broken" / "uv-receipt.toml").mkdir(parents=True)
    set_module_args({"tool_dir": str(tmp_path), "tools": ["broken"]})

    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_tool_receipt_info.main()

    assert "Cannot read the uv receipt of broken" in exc.value.args[0]["msg"], (
        "the failure names the tool"
    )


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "../escape"])
def test_tool_names_must_be_single_path_components(tmp_path: Path, name: str) -> None:
    """Refuse names that would address a path outside the tool directory."""
    set_module_args({"tool_dir": str(tmp_path), "tools": [name]})

    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_tool_receipt_info.main()

    assert "single path components" in exc.value.args[0]["msg"], "name rejected"


def test_check_mode_still_reads_and_never_reports_a_change(tmp_path: Path) -> None:
    """Answer in check mode as in a normal run, since reading is always safe."""
    _receipt(tmp_path, "lading", b"git = 1\n")

    result = run_module(
        uv_tool_receipt_info,
        {"_ansible_check_mode": True, "tool_dir": str(tmp_path), "tools": ["lading"]},
    )

    assert_is(result["changed"], False, "reading is never a change")
    assert_equal(result["receipts"][0]["content"], "git = 1\n", "content is read")


def test_failure_keeps_the_receipts_read_before_it(tmp_path: Path) -> None:
    """Return earlier observations when a later receipt cannot be read."""
    _receipt(tmp_path, "good", b"ok = 1\n")
    (tmp_path / "broken" / "uv-receipt.toml").mkdir(parents=True)
    set_module_args({"tool_dir": str(tmp_path), "tools": ["good", "broken", "later"]})

    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_tool_receipt_info.main()

    receipts = exc.value.args[0]["receipts"]
    assert_equal([entry["name"] for entry in receipts], ["good"], "earlier kept")
    assert_equal(receipts[0]["content"], "ok = 1\n", "its content is intact")
