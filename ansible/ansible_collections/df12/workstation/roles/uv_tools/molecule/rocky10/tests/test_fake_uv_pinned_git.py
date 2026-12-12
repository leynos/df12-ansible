"""Test how fake-uv records pinned Git requirements in its receipts.

The ``uv_tools`` role decides whether the post-turn quality hook is current from
the receipt uv writes, so the fixture has to reproduce the receipt layout the
role reads: ``git = "<url>?rev=<commit>"`` for a requirement pinned to a
revision and an ``install-path`` entry for each linked executable.
"""

from __future__ import annotations

import typing as typ

import pytest

if typ.TYPE_CHECKING:
    from pathlib import Path

    from fake_uv_helpers import FakeUvModule

REPOSITORY = "https://github.com/leynos/post-turn-quality-stop-hook"
REV = "a" * 40
PINNED_TARGET = f"post-turn-quality-stop-hook @ git+{REPOSITORY}@{REV}"


@pytest.fixture
def isolated_fake_uv(
    fake_uv: FakeUvModule, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> FakeUvModule:
    """Point the fake uv at a temporary state, executable and tool root."""
    monkeypatch.setattr(fake_uv, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(fake_uv, "TOOL_DIR", tmp_path / "bin")
    monkeypatch.setattr(fake_uv, "TOOL_ROOT", tmp_path / "tools")
    return fake_uv


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        (PINNED_TARGET, "post-turn-quality-stop-hook"),
        ("demo @ git+https://example.invalid/other-name", "demo"),
        (f"git+{REPOSITORY}@{REV}", "post-turn-quality-stop-hook"),
        (f"git+{REPOSITORY}.git", "post-turn-quality-stop-hook"),
        ("ruff==0.14.0", "ruff"),
    ],
)
def test_tool_name_from_requirement(
    fake_uv: FakeUvModule, target: str, expected: str
) -> None:
    """Take the tool name from a named requirement before the URL."""
    assert fake_uv._tool_name_from_target(target) == expected


def test_pinned_requirement_is_recorded_with_its_revision(
    isolated_fake_uv: FakeUvModule, tmp_path: Path
) -> None:
    """Record ``?rev=`` in the receipt, as uv does for a commit install."""
    isolated_fake_uv._install_tool(
        ["tool", "install", "--force", "--reinstall", PINNED_TARGET]
    )

    receipt = (tmp_path / "tools/post-turn-quality-stop-hook/uv-receipt.toml")
    assert f'git = "{REPOSITORY}?rev={REV}"' in receipt.read_text(encoding="utf-8")


def test_unpinned_requirement_records_no_revision(
    isolated_fake_uv: FakeUvModule, tmp_path: Path
) -> None:
    """Record a bare repository URL for an install from the default branch."""
    isolated_fake_uv._install_tool(["tool", "install", f"git+{REPOSITORY}.git"])

    receipt = (tmp_path / "tools/post-turn-quality-stop-hook/uv-receipt.toml")
    text = receipt.read_text(encoding="utf-8")
    assert f'git = "{REPOSITORY}"' in text
    assert "?rev=" not in text


def test_receipt_records_where_the_executable_was_linked(
    isolated_fake_uv: FakeUvModule, tmp_path: Path
) -> None:
    """Record the executable's install path so the role can check it."""
    isolated_fake_uv._install_tool(["tool", "install", PINNED_TARGET])

    receipt = (tmp_path / "tools/post-turn-quality-stop-hook/uv-receipt.toml")
    assert (
        f'install-path = "{tmp_path / "bin/post-turn-quality-stop-hook"}"'
        in receipt.read_text(encoding="utf-8")
    )
    assert (tmp_path / "bin/post-turn-quality-stop-hook").is_file()
