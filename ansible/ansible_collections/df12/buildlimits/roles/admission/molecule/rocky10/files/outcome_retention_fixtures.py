"""Build scaled cache-outcome stores and seed a migration fixture.

The Molecule scenario exercises the installed archive command against stores
written here in the package's documented on-disk format. Using scaled policies
and ordinary rows keeps the assertions about age and byte eviction fast, while
the seeded migration store proves that the role's rollout preserves an existing
salt, record domain and rows.

The script is standard-library only and runs under the managed host's
``/usr/bin/python3``; it neither imports the package nor decodes its archives.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import pathlib
import shutil
import sys
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

SALT_BYTES = 32
SEQUENCE_WIDTH = 12
FORMAT_NAME = "buildlimits-cache-outcomes"
MIB = 1024 * 1024
MIN_LARGE_HISTORY = 12 * MIB + 1
LARGE_SEGMENT_ROWS = 30_000


def _utc(moment: dt.datetime) -> str:
    """Format one aware moment the way the store's decoder reads it."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    return moment.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _private_directory(path: pathlib.Path) -> pathlib.Path:
    """Create one owner-only directory."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def _private_file(path: pathlib.Path, data: bytes) -> pathlib.Path:
    """Write one owner-only file."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    path.write_bytes(data)
    path.chmod(0o600)
    return path


def _header_line(salt_id: str, written_at: dt.datetime) -> str:
    """Return one version 1 store header line."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    return json.dumps(
        {
            "format": FORMAT_NAME,
            "version": 1,
            "salt_id": salt_id,
            "written_at": _utc(written_at),
        },
        separators=(",", ":"),
    )


def _row_line(observed_at: dt.datetime) -> str:
    """Return one version 1 window-summary row."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    return json.dumps(
        {
            "kind": "window_summary",
            "observed_at": _utc(observed_at),
            "server_version": "0.14.0",
            "window_groups": 1,
            "requests_not_compile": 0,
            "requests_not_cacheable": 0,
            "predicted_not_compile": 0,
            "predicted_declined": 0,
            "predicted_cacheable": 1,
        },
        separators=(",", ":"),
    )


def _document(salt_id: str, rows: list[dt.datetime], written_at: dt.datetime) -> bytes:
    """Encode one header and rows as a newline-terminated document."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    lines = [_header_line(salt_id, written_at)]
    lines.extend(_row_line(row) for row in rows)
    return ("\n".join(lines) + "\n").encode()


class _Segment(typ.NamedTuple):
    """One sealed segment's rows and seal moment."""

    rows: list[dt.datetime]
    sealed_at: dt.datetime


def _write_segment(
    sealed: pathlib.Path,
    salt_id: str,
    sequence: int,
    segment: _Segment,
) -> pathlib.Path:
    """Write one sealed segment and the metadata the inventory reads."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    name = f"segment-{sequence:0{SEQUENCE_WIDTH}d}.jsonl"
    content = _document(salt_id, segment.rows, segment.sealed_at)
    source = _private_file(sealed / name, content)
    rows = segment.rows
    metadata = {
        "schema": 1,
        "sequence": sequence,
        "salt_id": salt_id,
        "record_count": len(rows),
        "first_observed_at": _utc(min(rows)) if rows else None,
        "last_observed_at": _utc(max(rows)) if rows else None,
        "sealed_at": _utc(segment.sealed_at),
    }
    _private_file(
        sealed / f"{name}.meta.json",
        json.dumps(metadata, separators=(",", ":")).encode(),
    )
    return source


def _write_layout(
    root: pathlib.Path,
    salt_id: str,
    segments: list[_Segment],
    written_at: dt.datetime,
) -> dict[str, object]:
    """Write an active store and its sealed segments."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    _private_directory(root)
    # A header-only active file keeps the fixture's bytes in closed history.
    active = _private_file(
        root / "cache-outcomes.jsonl",
        (_header_line(salt_id, written_at) + "\n").encode(),
    )
    sealed = _private_directory(root / "cache-outcomes.sealed")
    _private_directory(root / "cache-outcomes.archive")
    sizes: list[int] = []
    for index, segment in enumerate(segments, start=1):
        source = _write_segment(sealed, salt_id, index, segment)
        sizes.append(source.stat().st_size)
    next_sequence = len(segments) + 1
    _private_file(root / "cache-outcomes.seq", f"{next_sequence}\n".encode())
    return {
        "active_bytes": active.stat().st_size,
        "segment_bytes": sizes,
        "next_sequence": next_sequence,
    }


def _write_config(
    path: pathlib.Path,
    *,
    max_age_days: int,
    max_bytes: int,
    max_records: int,
) -> None:
    """Write one supervisor configuration with the fixture's retention policy."""
    path.write_text(
        "\n".join([
            'cache_outcomes = "record"',
            f"cache_outcomes_max_age_days = {max_age_days}",
            f"cache_outcomes_max_bytes = {max_bytes}",
            f"cache_outcomes_max_records = {max_records}",
            "cache_outcomes_archive_headroom_bytes = 25165824",
            "cache_outcomes_archive_preset = 1",
            "",
        ]),
        encoding="utf-8",
    )
    path.chmod(0o600)


def _build_age_fixture(root: pathlib.Path, now: dt.datetime) -> dict[str, object]:
    """Build a store whose older sealed segment is wholly expired."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    fixture = _private_directory(root / "age")
    old_rows = [now - dt.timedelta(days=40), now - dt.timedelta(days=39)]
    new_rows = [now - dt.timedelta(hours=2), now - dt.timedelta(hours=1), now]
    layout = _write_layout(
        fixture,
        "fixture-salt",
        [
            _Segment(old_rows, now - dt.timedelta(days=40)),
            _Segment(new_rows, now - dt.timedelta(hours=1)),
        ],
        now,
    )
    config = fixture / "retention.toml"
    _write_config(config, max_age_days=1, max_bytes=15_000_000_000, max_records=0)
    return {
        "root": str(fixture),
        "config": str(config),
        "store": str(fixture / "cache-outcomes.jsonl"),
        "expected_records": len(new_rows),
        "expected_expired_sequence": 1,
        "expected_kept_sequence": 2,
        "layout": layout,
    }


def _build_byte_fixture(root: pathlib.Path, now: dt.datetime) -> dict[str, object]:
    """Build a store whose byte budget keeps only the newer sealed segment.

    Returns
    -------
    dict[str, object]
        Paths and the report values this fixture predicts.

    Raises
    ------
    SystemExit
        If the chosen budget does not separate the two segments.
    """
    fixture = _private_directory(root / "bytes")
    older = [now - dt.timedelta(hours=4) for _ in range(4)]
    newer = [now - dt.timedelta(hours=1) for _ in range(3)]
    layout = _write_layout(
        fixture,
        "fixture-salt",
        [
            _Segment(older, now - dt.timedelta(hours=4)),
            _Segment(newer, now - dt.timedelta(hours=1)),
        ],
        now,
    )
    active_bytes = typ.cast("int", layout["active_bytes"])
    segment_bytes = typ.cast("list[int]", layout["segment_bytes"])
    # Leave room for the active header and the newer segment only, so an
    # oldest-first plan must remove the older sequence and keep the newer one.
    budget = active_bytes + segment_bytes[1] + 16
    if budget >= active_bytes + sum(segment_bytes):
        msg = "byte fixture budget did not separate the segments"
        raise SystemExit(msg)
    config = fixture / "retention.toml"
    _write_config(config, max_age_days=0, max_bytes=budget, max_records=0)
    return {
        "root": str(fixture),
        "config": str(config),
        "store": str(fixture / "cache-outcomes.jsonl"),
        "budget_bytes": budget,
        "expected_kept_sequence": 2,
        "expected_removed_sequence": 1,
        "layout": layout,
    }


def _build_large_fixture(root: pathlib.Path, now: dt.datetime) -> dict[str, object]:
    """Build closed history beyond the legacy 10,000-row and 12 MiB bounds.

    Returns
    -------
    dict[str, object]
        Paths and the report values this fixture predicts.

    Raises
    ------
    SystemExit
        If the generated history does not exceed the legacy 12 MiB bound.
    """
    fixture = _private_directory(root / "large")
    rows = [now - dt.timedelta(minutes=1)] * LARGE_SEGMENT_ROWS
    layout = _write_layout(
        fixture,
        "fixture-salt",
        [_Segment(rows, now), _Segment(rows, now)],
        now,
    )
    total = sum(typ.cast("list[int]", layout["segment_bytes"]))
    if total < MIN_LARGE_HISTORY:
        msg = f"large fixture is only {total} logical bytes"
        raise SystemExit(msg)
    config = fixture / "retention.toml"
    _write_config(config, max_age_days=0, max_bytes=0, max_records=0)
    return {
        "root": str(fixture),
        "config": str(config),
        "store": str(fixture / "cache-outcomes.jsonl"),
        "expected_records": 2 * LARGE_SEGMENT_ROWS,
        "minimum_logical_bytes": MIN_LARGE_HISTORY,
        "layout": layout,
    }


def build_fixtures(root: pathlib.Path) -> dict[str, object]:
    """Build every scaled retention fixture below *root*.

    Parameters
    ----------
    root : pathlib.Path
        Directory the fixture trees are created below.

    Returns
    -------
    dict[str, object]
        One document per fixture, with paths and predicted report values.
    """
    # A repeated verification must start from empty stores: left-over archives
    # make the archiver reconcile instead of archive, which changes the report.
    shutil.rmtree(root, ignore_errors=True)
    _private_directory(root)
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    return {
        "age": _build_age_fixture(root, now),
        "bytes": _build_byte_fixture(root, now),
        "large": _build_large_fixture(root, now),
    }


def seed_store(root: pathlib.Path) -> dict[str, object]:
    """Create one salt, active store and manifest for the migration check.

    The salt is generated once. A second run reads the existing manifest and
    leaves the seeded files alone, so a repeated prepare cannot change the
    identity the supervisor has already adopted.

    Parameters
    ----------
    root : pathlib.Path
        The owner's buildlimits state directory.

    Returns
    -------
    dict[str, object]
        The salt and the markers verify asserts against.
    """
    manifest_path = root / "migration-fixture.json"
    if manifest_path.exists():
        return typ.cast(
            "dict[str, object]",
            json.loads(manifest_path.read_text(encoding="utf-8")),
        )
    _private_directory(root)
    _private_directory(root / "cache-outcomes.sealed")
    _private_directory(root / "cache-outcomes.archive")
    key = os.urandom(SALT_BYTES)
    salt_id = hmac.new(key, b"buildlimits-salt-id", hashlib.sha256).hexdigest()
    _private_file(root / "cache-outcomes.salt", key)
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    rows = [now - dt.timedelta(minutes=5), now - dt.timedelta(minutes=4)]
    store = _private_file(root / "cache-outcomes.jsonl", _document(salt_id, rows, now))
    manifest = {
        "salt_b64": base64.b64encode(key).decode("ascii"),
        "salt_id": salt_id,
        "records": len(rows),
        "row_markers": [_utc(row) for row in rows],
        "row_documents": [json.loads(_row_line(row)) for row in rows],
        "store_bytes": store.stat().st_size,
    }
    _private_file(manifest_path, json.dumps(manifest).encode())
    return manifest


def _parser() -> argparse.ArgumentParser:
    """Build the two-fixture command parser."""  # ruff: ignore[docstring-missing-returns] - Private fixture helper; its one-line contract is local.
    parser = argparse.ArgumentParser(prog="outcome-retention-fixtures")
    subcommands = parser.add_subparsers(dest="command", required=True)
    fixtures = subcommands.add_parser("fixtures", help="build scaled fixtures")
    fixtures.add_argument("root", type=pathlib.Path)
    seed = subcommands.add_parser("seed-store", help="seed the migration store")
    seed.add_argument("root", type=pathlib.Path)
    return parser


def main(argv: cabc.Sequence[str] | None = None) -> int:
    """Run one fixture command and print its JSON document.

    Parameters
    ----------
    argv : Sequence[str] | None
        Command-line arguments; ``sys.argv[1:]`` when None.

    Returns
    -------
    int
        Zero on success.
    """
    options = _parser().parse_args(argv)
    root = options.root.absolute()
    if options.command == "seed-store":
        document = seed_store(root)
    else:
        document = build_fixtures(root)
    json.dump(document, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
