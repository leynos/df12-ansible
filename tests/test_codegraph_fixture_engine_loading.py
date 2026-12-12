"""Load the stand-in engine's request helper without touching ``sys.path``.

The scenario's engine is promoted away from its sibling helper and must use the
root-owned support copy. These tests pin the fixture-only loader: the sibling
wins, the support copy is the fallback, a same-named module on ``sys.path`` or
in ``sys.modules`` cannot stand in, and a missing helper names both candidates.
The real sibling layout is driven through ``--help`` as a subprocess, matching
the import smoke check ``prepare.yml`` runs against the promoted copy.

Run with::

    uv run pytest tests/test_codegraph_fixture_engine_loading.py
"""

from __future__ import annotations

import collections.abc as cabc
import importlib.util
import pathlib
import shutil
import subprocess
import sys
import types

import pytest
from conftest import REPO_ROOT

SCENARIO_FILES = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files"
)
ENGINE = SCENARIO_FILES / "codegraph_engine.py"
HELPER_NAME = "codegraph_fixture_requests.py"
PUBLIC_HELPER = "codegraph_fixture_requests"


@pytest.fixture(autouse=True)
def _restore_interpreter_state() -> cabc.Iterator[None]:
    """Restore ``sys.path`` and ``sys.modules`` after each loading test."""
    paths = list(sys.path)
    modules = dict(sys.modules)
    yield
    sys.path[:] = paths
    sys.modules.clear()
    sys.modules.update(modules)


def _write_helper(directory: pathlib.Path, marker: str) -> pathlib.Path:
    """Write a helper whose responder identifies its origin by *marker*."""
    directory.mkdir(parents=True, exist_ok=True)
    helper = directory / HELPER_NAME
    helper.write_text(
        f"def _answer_requests(*_args):\n    return {marker!r}\n",
        encoding="utf-8",
    )
    return helper


def _engine_copy(directory: pathlib.Path, marker: str) -> pathlib.Path:
    """Copy the engine beside a bootstrap helper so its import can bind."""
    directory.mkdir(parents=True, exist_ok=True)
    engine = directory / ENGINE.name
    shutil.copy2(ENGINE, engine)
    _write_helper(directory, marker)
    return engine


def _load_engine(path: pathlib.Path) -> types.ModuleType:
    """Execute one engine copy by path and return the loaded module."""
    spec = importlib.util.spec_from_file_location("codegraph_engine_under_test", path)
    assert spec is not None and spec.loader is not None, f"cannot load {path}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_sibling_helper_is_preferred(tmp_path: pathlib.Path) -> None:
    """A source-tree engine binds its sibling helper before the support copy."""
    engine = _load_engine(_engine_copy(tmp_path / "engine", "sibling"))
    support = _write_helper(tmp_path / "support", "support")

    responder = engine._load_answer_requests(
        script_directory=tmp_path / "engine",
        support_directory=support.parent,
    )

    assert responder() == "sibling", "the sibling helper must win when present"


def test_the_support_copy_is_the_promoted_fallback(tmp_path: pathlib.Path) -> None:
    """A promoted engine with no sibling uses the root-owned support helper."""
    engine = _load_engine(_engine_copy(tmp_path / "engine", "bootstrap"))
    support = _write_helper(tmp_path / "support", "support")

    responder = engine._load_answer_requests(
        script_directory=tmp_path / "promoted",
        support_directory=support.parent,
    )

    assert responder() == "support", "the support helper must be the fallback"


def test_a_module_on_sys_path_cannot_stand_in_for_the_helper(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A same-named module earlier on ``sys.path`` must not be imported."""
    engine = _load_engine(_engine_copy(tmp_path / "engine", "sibling"))
    _write_helper(tmp_path / "shadow", "shadow")
    monkeypatch.syspath_prepend(str(tmp_path / "shadow"))
    paths = list(sys.path)

    responder = engine._load_answer_requests(
        script_directory=tmp_path / "engine",
        support_directory=tmp_path / "support",
    )

    assert responder() == "sibling", "the by-path load must ignore sys.path"
    assert sys.path == paths, "loading must leave sys.path untouched"


def test_the_public_helper_name_is_neither_read_nor_written(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The private module name must not shadow the helper's public name."""
    engine = _load_engine(_engine_copy(tmp_path / "engine", "sibling"))
    existing = types.ModuleType(PUBLIC_HELPER)
    existing.__dict__["_answer_requests"] = lambda: "imported"
    monkeypatch.setitem(sys.modules, PUBLIC_HELPER, existing)

    responder = engine._load_answer_requests(
        script_directory=tmp_path / "engine",
        support_directory=tmp_path / "support",
    )

    assert responder() == "sibling", "the existing module slot must not answer"
    assert sys.modules[PUBLIC_HELPER] is existing, (
        "loading must not overwrite the helper's public module slot"
    )


def test_a_missing_helper_names_both_candidates(tmp_path: pathlib.Path) -> None:
    """A missing helper must name the sibling and support paths it tried."""
    engine = _load_engine(_engine_copy(tmp_path / "engine", "bootstrap"))
    script_directory = tmp_path / "no-sibling"
    support_directory = tmp_path / "no-support"

    with pytest.raises(FileNotFoundError) as error:
        engine._load_answer_requests(
            script_directory=script_directory,
            support_directory=support_directory,
        )

    message = str(error.value)
    assert str(script_directory / HELPER_NAME) in message, message
    assert str(support_directory / HELPER_NAME) in message, message


def test_the_real_sibling_engine_answers_help(tmp_path: pathlib.Path) -> None:
    """The real sibling layout still passes the promoted-layout import smoke."""
    engine = _engine_copy(tmp_path / "engine", "bootstrap")
    shutil.copy2(SCENARIO_FILES / HELPER_NAME, engine.parent / HELPER_NAME)

    result = subprocess.run(
        [sys.executable, str(engine), "--help"],
        capture_output=True,
        check=False,
        text=True,
        shell=False,
    )

    assert result.returncode == 0, result.stderr
    assert "usage:" in result.stdout, result.stdout
