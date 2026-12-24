"""Which of a plugin's recorded installations the helper must have read.

Claude Code records one installation per scope and project, loads one of them in
a session, and does not fall back to another when that copy is gone. The role
changes the user's settings, which apply in every directory, so the helper calls
a plugin "other" only when every installation a session could still load was
read. A record of a project whose directory no longer exists can be loaded by no
session, and Claude Code does not prune it.
"""

from __future__ import annotations

import typing as typ

import pytest
from rust_lsp_plugins_support import PYTHON, RUST, write_json, write_settings

if typ.TYPE_CHECKING:
    import types
    from pathlib import Path


def _record(
    root: Path, label: str, servers: dict[str, typ.Any] | None, **fields: object
) -> dict[str, object]:
    """Build an install record; its copy exists only when *servers* is given."""
    install = root / "plugins/cache/m/p" / label
    if servers is not None:
        write_json(
            install / ".claude-plugin/plugin.json",
            {"name": "p", "lspServers": servers},
        )
    return {"installPath": str(install), "entryDeclarations": {}, **fields}


def _classify(
    helper: types.ModuleType,
    root: Path,
    records: list[dict[str, object]],
    **settings: object,
) -> dict[str, typ.Any]:
    """Record *records* for ``p@m``, enable it and classify it."""
    write_json(root / "plugins/installed_plugins.json", {"plugins": {"p@m": records}})
    path = write_settings(root, {"p@m": True}, **settings)
    return helper.classify(root, [path], frozenset())


@pytest.mark.parametrize(
    "scope",
    [
        pytest.param({"scope": "user"}, id="user"),
        pytest.param({"scope": "managed"}, id="managed"),
        pytest.param({}, id="no-scope"),
        pytest.param({"scope": "local"}, id="local-without-a-path"),
    ],
)
def test_a_missing_copy_is_not_hidden_by_a_readable_one(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path, scope: dict[str, object]
) -> None:
    """A readable record says nothing about the copy a session would load.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch configuration directory.
    scope : dict[str, object]
        The scope fields of the record whose copy is missing.
    """
    (tmp_path / "project").mkdir()
    records = [
        _record(tmp_path, "gone", None, **scope),
        _record(
            tmp_path,
            "read",
            PYTHON,
            scope="project",
            projectPath=str(tmp_path / "project"),
        ),
    ]

    report = _classify(rust_lsp_plugins, tmp_path, records)

    assert report["unidentified"] == ["p@m"], "an unread copy may declare Rust"
    assert report["other"] == [], "it must not be reported as serving no Rust"
    assert "gone" in report["problems"]["p@m"], "the report must name the copy"


@pytest.mark.parametrize("scope", ["project", "local"])
def test_a_missing_copy_of_an_existing_project_is_unidentified(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path, scope: str
) -> None:
    """A session in that project would load the unread copy.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch configuration directory.
    scope : str
        The scope of the project's record.
    """
    (tmp_path / "project").mkdir()
    records = [
        _record(tmp_path, "read", PYTHON, scope="user"),
        _record(
            tmp_path,
            "gone",
            None,
            scope=scope,
            projectPath=str(tmp_path / "project"),
        ),
    ]

    report = _classify(rust_lsp_plugins, tmp_path, records)

    assert report["unidentified"] == ["p@m"], "an unread copy may declare Rust"


@pytest.mark.parametrize(
    "servers",
    [pytest.param(None, id="copy-gone"), pytest.param(RUST, id="copy-declares-rust")],
)
def test_the_record_of_a_deleted_project_is_disregarded(
    rust_lsp_plugins: types.ModuleType,
    tmp_path: Path,
    servers: dict[str, typ.Any] | None,
) -> None:
    """No session can load it, so it neither blocks a run nor names a server.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch configuration directory.
    servers : dict[str, object] | None
        What the deleted project's copy declares, or None when it is gone.
    """
    records = [
        _record(tmp_path, "read", PYTHON, scope="user"),
        _record(
            tmp_path,
            "stale",
            servers,
            scope="project",
            projectPath=str(tmp_path / "deleted"),
        ),
    ]

    report = _classify(rust_lsp_plugins, tmp_path, records)

    assert report["other"] == ["p@m"], "only loadable installations count"


def test_a_deleted_projects_copy_is_not_evidence_of_the_plugins_files(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """A copy no session loads does not show what a future install declares.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch directory.
    """
    records = [
        _record(
            tmp_path,
            "stale",
            PYTHON,
            scope="project",
            projectPath=str(tmp_path / "deleted"),
        )
    ]

    report = _classify(rust_lsp_plugins, tmp_path, records)

    assert report["unidentified"] == ["p@m"], "nothing loadable was read"


def test_a_rust_server_found_beside_a_missing_copy_is_still_reported(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """A plugin known to serve Rust is switched off, whatever else is unread.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch directory.
    """
    records = [
        _record(tmp_path, "gone", None, scope="user"),
        _record(tmp_path, "read", RUST, scope="managed"),
    ]

    report = _classify(rust_lsp_plugins, tmp_path, records)

    assert report["serving_rust"] == ["p@m"], "one Rust declaration is enough"


def test_a_local_marketplace_does_not_stand_in_for_a_missing_copy(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """The marketplace's files may differ from the installation that is gone.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch directory.
    """
    market = tmp_path / "m"
    write_json(
        market / ".claude-plugin/marketplace.json",
        {"name": "m", "plugins": [{"name": "p", "source": "./p"}]},
    )
    (market / "p").mkdir()

    report = _classify(
        rust_lsp_plugins,
        tmp_path,
        [_record(tmp_path, "gone", None, scope="user")],
        extraKnownMarketplaces={
            "m": {"source": {"source": "directory", "path": str(market)}}
        },
    )

    assert report["unidentified"] == ["p@m"], "the installed copy was not read"
