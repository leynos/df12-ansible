"""Tests for the scenario-owned fixture bundle builder.

The bundle is read back with ``tarfile`` rather than through the module's own
report, so the archive's inventory, bytes, modes and ownership are observed
independently of the code that wrote them.

Run with::

    uv run pytest tests/test_codegraph_fixture_bundle.py
"""

from __future__ import annotations

import hashlib
import re
import tarfile
import types
import typing as typ
from pathlib import Path

import pytest
from codegraph_fixture_staging_support import fail, load_module, run

MODULE = "codegraph_fixture_bundle"


@pytest.fixture(name="bundle")
def bundle_fixture() -> types.ModuleType:
    """Return a freshly loaded copy of the module."""
    return load_module(MODULE)


@pytest.fixture(name="source")
def source_fixture(tmp_path: Path) -> Path:
    """Return a source tree with two fixture files."""
    root = tmp_path / "files"
    root.mkdir()
    (root / "a.py").write_bytes(b"print('a')\n")
    (root / "run.sh").write_bytes(b"#!/bin/sh\necho run\n")
    return root


def _args(
    source: Path, tmp_path: Path, files: object | None = None
) -> dict[str, object]:
    """Return module arguments for *files*, or the default manifest."""
    manifest = (
        [
            {"src": "a.py", "dest": "a.py", "mode": "0644"},
            {"src": "run.sh", "dest": "renamed-run", "mode": "0755"},
        ]
        if files is None
        else files
    )
    return {
        "src_root": str(source),
        "archive": str(tmp_path / "out" / "bundle.tar"),
        "files": manifest,
    }


def test_archive_holds_exactly_the_manifest(
    bundle: types.ModuleType, source: Path, tmp_path: Path
) -> None:
    """Inventory, bytes, modes, ownership and names match the manifest."""
    payload = run(bundle, _args(source, tmp_path))
    assert payload["changed"] is True, (
        "Inventory, bytes, modes, ownership and names match the manifest"
    )
    with tarfile.open(str(payload["archive"])) as tar:
        members = tar.getmembers()
        assert [m.name for m in members] == ["a.py", "renamed-run"], (
            "Inventory, bytes, modes, ownership and names match the manifest"
        )
        assert [oct(m.mode) for m in members] == ["0o644", "0o755"], (
            "Inventory, bytes, modes, ownership and names match the manifest"
        )
        assert {(m.uid, m.gid, m.uname, m.gname) for m in members} == {
            (0, 0, "root", "root")
        }, "Inventory, bytes, modes, ownership and names match the manifest"
        assert all(m.isreg() for m in members), (
            "Inventory, bytes, modes, ownership and names match the manifest"
        )
        extracted = tar.extractfile("renamed-run")
        assert extracted is not None, (
            "Inventory, bytes, modes, ownership and names match the manifest"
        )
        assert extracted.read() == b"#!/bin/sh\necho run\n", (
            "Inventory, bytes, modes, ownership and names match the manifest"
        )
    assert (
        payload["sha256"]
        == hashlib.sha256(
            Path(typ.cast("str", payload["archive"])).read_bytes()
        ).hexdigest()
    ), "Inventory, bytes, modes, ownership and names match the manifest"


def test_repeat_run_is_a_no_op_with_identical_bytes(
    bundle: types.ModuleType, source: Path, tmp_path: Path
) -> None:
    """The same manifest gives the same bytes and no change."""
    first = run(bundle, _args(source, tmp_path))
    second = run(bundle, _args(source, tmp_path))
    assert second["changed"] is False, (
        "The same manifest gives the same bytes and no change"
    )
    assert second["sha256"] == first["sha256"], (
        "The same manifest gives the same bytes and no change"
    )


def test_changed_source_changes_the_archive(
    bundle: types.ModuleType, source: Path, tmp_path: Path
) -> None:
    """Edited source content replaces the archive."""
    first = run(bundle, _args(source, tmp_path))
    (source / "a.py").write_bytes(b"print('b')\n")
    second = run(bundle, _args(source, tmp_path))
    assert second["changed"] is True, "Edited source content replaces the archive"
    assert second["sha256"] != first["sha256"], (
        "Edited source content replaces the archive"
    )


def test_check_mode_writes_nothing(
    bundle: types.ModuleType, source: Path, tmp_path: Path
) -> None:
    """Check mode predicts the change without creating the archive."""
    args = _args(source, tmp_path)
    payload = run(bundle, args, check_mode=True)
    assert payload["changed"] is True, (
        "Check mode predicts the change without creating the archive"
    )
    assert not Path(typ.cast("str", args["archive"])).exists(), (
        "Check mode predicts the change without creating the archive"
    )


def test_unlisted_files_never_enter_the_bundle(
    bundle: types.ModuleType, source: Path, tmp_path: Path
) -> None:
    """Stray caches beside the sources are ignored."""
    (source / "__pycache__").mkdir()
    (source / "__pycache__" / "a.pyc").write_bytes(b"x")
    (source / "extra.py").write_bytes(b"x")
    payload = run(bundle, _args(source, tmp_path))
    assert [m["dest"] for m in typ.cast("list[dict]", payload["members"])] == [
        "a.py",
        "renamed-run",
    ], "Stray caches beside the sources are ignored"


def _entry(**overrides: str) -> dict[str, str]:
    """Return one manifest or directory entry with *overrides* applied."""
    return {"src": "a.py", "dest": "a.py", "mode": "0644", **overrides}


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        pytest.param([], "non-empty list", id="empty"),
        pytest.param(["x"], "unable to convert to dict", id="not-a-mapping"),
        pytest.param([{"src": "a.py"}], "keys must be", id="missing-keys"),
        pytest.param([_entry(dest="/etc/a")], "relative, normalised", id="absolute"),
        pytest.param([_entry(dest="../a")], "relative, normalised", id="dotdot"),
        pytest.param([_entry(dest="./a")], "relative, normalised", id="dot"),
        pytest.param([_entry(mode="rw")], "octal string", id="bad-mode"),
        pytest.param([_entry(), _entry()], "already used at files", id="repeat"),
        pytest.param([_entry(src="/etc/passwd")], "relative to src_root", id="abs-src"),
        pytest.param([_entry(src="../outside")], "escapes|could not read", id="escape"),
        pytest.param([_entry(src="missing.py")], "could not read", id="missing"),
        pytest.param([_entry(src="dir")], "not a regular file", id="directory"),
    ],
)
def test_invalid_manifests_write_no_archive(
    bundle: types.ModuleType,
    source: Path,
    files: object,
    expected: str,
) -> None:
    """Every invalid manifest fails before the archive exists."""
    (source / "dir").mkdir()
    (source.parent / "outside").write_bytes(b"x")
    args = _args(source, source.parent, files)
    payload = fail(bundle, args)
    assert re.search(expected, str(payload["msg"])), (
        "Every invalid manifest fails before the archive exists"
    )
    assert not Path(typ.cast("str", args["archive"])).exists(), (
        "Every invalid manifest fails before the archive exists"
    )


def test_symbolic_link_source_is_refused(
    bundle: types.ModuleType, source: Path, tmp_path: Path
) -> None:
    """A source link, even to a file inside the root, is refused."""
    (source / "link.py").symlink_to(source / "a.py")
    payload = fail(bundle, _args(source, tmp_path, [_entry(src="link.py")]))
    assert "symbolic link" in str(payload["msg"]), (
        "A source link, even to a file inside the root, is refused"
    )


def test_relative_paths_are_refused(bundle: types.ModuleType, source: Path) -> None:
    """The root and archive must both be absolute."""
    payload = fail(
        bundle,
        {"src_root": str(source), "archive": "rel.tar", "files": [_entry()]},
    )
    assert "archive: must be an absolute path" in str(payload["msg"]), (
        "The root and archive must both be absolute"
    )
