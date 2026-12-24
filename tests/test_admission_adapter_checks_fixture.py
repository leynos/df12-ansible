"""Failure-path contracts for the admission scenario's queued proxy compile."""

from __future__ import annotations

import importlib.util
import lzma
import os
import shutil
import subprocess
import threading
import types
import typing as typ

import pytest
from conftest import REPO_ROOT

if typ.TYPE_CHECKING:
    from pathlib import Path

CHECKS = (
    REPO_ROOT / "ansible/ansible_collections/df12/buildlimits/roles/admission"
    "/molecule/rocky10/files/adapter_checks.py"
)
TOKENS = 2
# Far beyond the time limit, so only the fixture's kill can end the child in it.
CHILD_SECONDS = 60
TIME_LIMIT_SECONDS = 20.0


class _Observation(typ.NamedTuple):
    """What one failed `proxy_order` left behind."""

    error: BaseException | None
    finished_in_time: bool
    returncodes: list[int | None]
    pool: bytes


@pytest.fixture(name="checks")
def checks_fixture() -> types.ModuleType:
    """Load the real scenario fixture by path."""
    spec = importlib.util.spec_from_file_location("adapter_checks_under_test", CHECKS)
    assert spec is not None and spec.loader is not None, f"cannot load {CHECKS}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _script(path: Path, body: str) -> str:
    """Write one executable shell stand-in."""
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return str(path)


def _fail_proxy_order(
    checks: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> _Observation:
    """Run `proxy_order` against a compile that does not end by itself."""
    sleep = shutil.which("sleep")
    assert sleep is not None, "the test needs sleep on PATH"
    build = checks.Build(
        _script(tmp_path / "adapter", f"exec {sleep} {CHILD_SECONDS}"),
        _script(tmp_path / "rustc", f"echo {tmp_path}"),
        tmp_path,
    )
    children: list[subprocess.Popen[bytes]] = []

    class _Recorded(subprocess.Popen):
        """Remember the compile so that its reaping can be checked."""

        def __init__(self, *args: typ.Any, **kwargs: typ.Any) -> None:  # ruff: ignore[any-type] - forwards Popen's signature.
            """Start the process as Popen does, and keep the compile."""
            super().__init__(*args, **kwargs)
            # `subprocess.run` builds on Popen too: keep only the compile.
            if typ.cast("list[str]", self.args)[0] == build.adapter:
                children.append(self)

    fifo = tmp_path / "tokens"
    os.mkfifo(fifo)
    # A fifo forgets its contents once nothing holds it open.
    pool = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
    os.write(pool, b"+" * TOKENS)
    errors: list[BaseException] = []

    def observe() -> None:
        """Keep whatever `proxy_order` raises for the test thread."""
        try:
            checks.proxy_order(build, "status", str(fifo), TOKENS)
        except BaseException as error:  # ruff: ignore[blind-except] - handed to the test thread.
            errors.append(error)

    monkeypatch.setattr(checks.subprocess, "Popen", _Recorded)
    worker = threading.Thread(target=observe, daemon=True)
    try:
        worker.start()
        worker.join(TIME_LIMIT_SECONDS)
        finished_in_time = not worker.is_alive()
        returncodes = [child.returncode for child in children]
        if not finished_in_time:
            for child in children:
                child.kill()
            worker.join(TIME_LIMIT_SECONDS)
        try:
            left = os.read(pool, TOKENS * 4)
        except BlockingIOError:
            left = b""
    finally:
        os.close(pool)
    error = errors[0] if errors else None
    return _Observation(error, finished_in_time, returncodes, left)


def _assert_cleaned_up(observed: _Observation) -> None:
    """Require a prompt failure, a reaped child and each token back once."""
    assert observed.finished_in_time, "proxy_order waited for the queued child"
    assert len(observed.returncodes) == 1, observed.returncodes
    assert observed.returncodes[0] is not None, "the child was not reaped"
    assert observed.pool == b"+" * TOKENS, f"the pool holds {observed.pool!r}"


def test_failed_observation_returns_tokens_and_reaps_the_queued_compile(
    checks: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A status failure while the compile is queued does not stall the fixture."""

    def fail(_status: str) -> int:
        """Stand in for a status query that fails."""
        msg = "status unavailable"
        raise RuntimeError(msg)

    monkeypatch.setattr(checks, "_queued", fail)

    observed = _fail_proxy_order(checks, monkeypatch, tmp_path)

    _assert_cleaned_up(observed)
    assert str(observed.error) == "status unavailable", repr(observed.error)


def test_overrunning_compile_is_killed_without_returning_tokens_twice(
    checks: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A compile that outlives its deadline after admission is not waited on."""
    monkeypatch.setattr(checks, "_queued", lambda _status: 1)
    monkeypatch.setattr(checks, "DEADLINE_SECONDS", 1.0)

    observed = _fail_proxy_order(checks, monkeypatch, tmp_path)

    _assert_cleaned_up(observed)
    assert isinstance(observed.error, subprocess.TimeoutExpired), repr(observed.error)


def test_retained_reads_the_active_store_segments_and_archive(
    checks: types.ModuleType, tmp_path: Path
) -> None:
    """A row is found whichever of the three places the history moved it to."""
    active = tmp_path / "cache-outcomes.jsonl"
    sealed = tmp_path / "cache-outcomes.sealed" / "1.jsonl"
    archived = tmp_path / "cache-outcomes.archive" / "0.jsonl.xz"
    for path in (sealed, archived):
        path.parent.mkdir()
    active.write_text('{"row": "active"}\n', encoding="utf-8")
    sealed.write_text('{"row": "sealed"}\n', encoding="utf-8")
    archived.write_bytes(lzma.compress(b'{"row": "archived"}\n'))
    # Metadata beside a segment is not history.
    sealed.with_name("1.meta.json").write_text('{"row": "meta"}', encoding="utf-8")

    observed = checks.retained(tmp_path)

    assert observed == {
        "documents": [{"row": "active"}, {"row": "sealed"}, {"row": "archived"}]
    }, observed
