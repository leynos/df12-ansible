"""Verify shared skill transactions under independent process contention."""

from __future__ import annotations

import dataclasses
import json
import multiprocessing
import os
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    file_lock,
    registry_lock,
    skill_pack_publish,
    skill_repo_cache,
    skill_repo_sources,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    GitModule,
    upstream,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import contextlib
    from multiprocessing.process import BaseProcess
    from multiprocessing.queues import Queue
    from multiprocessing.synchronize import Event


class _WorkerResult(typ.TypedDict):
    """Convergence evidence returned by one private spawned worker."""

    owner: str
    process_id: int
    fetches: int
    changed: bool


@dataclasses.dataclass(frozen=True, slots=True)
class _WorkerRequest:
    """Pickleable inputs and synchronization channels for one transaction."""

    owner: str
    url: str
    cache: Path
    root: Path
    watched_lock: Path
    contended: Event
    results: Queue[_WorkerResult]


@dataclasses.dataclass(frozen=True, slots=True)
class _Scenario:
    """Private filesystem inputs and the exact production lock to hold."""

    url: str
    cache: Path
    root: Path
    watched_lock: Path
    lock: contextlib.AbstractContextManager


def _prepare_scenario(tmp_path: Path, lock_kind: str) -> _Scenario:
    """Prepare a cold repository or a warm cache without publishing packs."""
    url = upstream(tmp_path / "upstream")
    cache, root = tmp_path / "cache", tmp_path / "installed"
    operator = root / "operator" / "SKILL.md"
    operator.parent.mkdir(parents=True)
    operator.write_bytes(b"operator-owned pack\n")
    operator.chmod(0o600)
    spec = skill_repo_sources.normalize_repositories([url])[0]
    skill_repo_cache.prepare_cache_directory(cache)
    if lock_kind == "cache":
        watched_lock = cache / "locks" / f"repo-{spec.slug}.lock"
        lock = file_lock.exclusive_lock(watched_lock)
    else:
        skill_repo_cache.resolve_repository(GitModule(), spec, cache, 300)
        # Holding the real helper creates the file without duplicating the
        # production destination-path hashing algorithm.
        publication_locks = Path.home() / ".cache/agent-skills-git/locks"
        with skill_pack_publish._destination_lock(GitModule(), root.resolve()):
            watched_lock = next(publication_locks.glob("destination-*.lock"))
        lock = skill_pack_publish._destination_lock(GitModule(), root.resolve())
    return _Scenario(url, cache, root, watched_lock, lock)


def _converge(module: GitModule, request: _WorkerRequest) -> dict:
    """Invoke the real shared engine with the same cache-age policy."""
    return skill_pack_publish.manage_skill_repository_packs(
        module,
        str(request.root),
        request.owner,
        repositories=[request.url],
        cache_dir=str(request.cache),
        cache_max_age=300,
    )


def _worker(request: _WorkerRequest) -> None:
    """Observe native lock contention, then complete a real transaction."""
    native_try_lock = registry_lock._try_acquire_exclusive_lock

    def observe_contention(descriptor: int) -> bool:
        """Signal only after a native failed acquisition on the selected lock."""
        acquired = native_try_lock(descriptor)
        actual_lock = Path(f"/proc/self/fd/{descriptor}").readlink()
        if not acquired and actual_lock == request.watched_lock:
            request.contended.set()
        return acquired

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(registry_lock, "_try_acquire_exclusive_lock", observe_contention)
        module = GitModule()
        result = _converge(module, request)
        request.results.put({
            "owner": request.owner,
            "process_id": os.getpid(),
            "fetches": sum("fetch" in command for command in module.commands),
            "changed": result["changed"],
        })


def _stop_owned_workers(processes: cabc.Sequence[BaseProcess]) -> None:
    """Clean up only the processes this test explicitly spawned."""
    for process in processes:
        if process.pid is None:
            process.close()
            continue
        if process.is_alive():
            process.terminate()
        process.join(timeout=5)
        if process.is_alive():
            process.kill()
            process.join(timeout=5)
        process.close()


def _wait_for_native_contention(
    scenario: _Scenario,
    requests: list[_WorkerRequest],
    processes: cabc.Sequence[BaseProcess],
) -> None:
    """Hold the production lock until both spawned agents actually contend."""
    with scenario.lock:
        for process in processes:
            process.start()
        for request in requests:
            assert request.contended.wait(timeout=30), (
                f"{request.owner} did not contend on {scenario.watched_lock}"
            )
        assert not (scenario.root / ".agent-skills-git.json").exists(), (
            "Publication must wait until the held native lock is released"
        )
        assert not (scenario.root / "demo").exists(), (
            "No partial pack may appear while either worker is blocked"
        )


def _operator_snapshot(path: Path) -> tuple[bytes, int, int]:
    """Record unrelated pack contents and metadata without depending on atime."""
    details = path.stat()
    return path.read_bytes(), details.st_mode, details.st_mtime_ns


def _assert_complete_publication(root: Path) -> None:
    """Assert complete pack bytes, executable mode, and both native owners."""
    pack = root / "demo"
    expected = {
        "SKILL.md": b"# Fixture\n",
        "payload.bin": b"\x00\xff\x80\n",
        "scripts/run": b"#!/bin/sh\nexit 0\n",
    }
    actual = {
        str(path.relative_to(pack)): path.read_bytes()
        for path in pack.rglob("*")
        if path.is_file()
    }
    assert actual == expected, "Both processes must publish the complete pack"
    modes = {name: (pack / name).stat().st_mode & 0o777 for name in expected}
    assert modes == {"SKILL.md": 0o644, "payload.bin": 0o644, "scripts/run": 0o755}, (
        "Shared publication must retain both regular and executable file modes"
    )
    manifest = json.loads((root / ".agent-skills-git.json").read_text())
    assert manifest["packs"]["demo"]["owners"] == ["codex", "goose"], (
        "Destination serialization must preserve both owners"
    )


def _join_completed_workers(processes: cabc.Sequence[BaseProcess]) -> None:
    """Join private workers within the bound and require successful exits."""
    for process in processes:
        process.join(timeout=30)
        assert process.exitcode == 0, "A spawned transaction failed to complete"


def _assert_worker_results(evidence: list[_WorkerResult], lock_kind: str) -> None:
    """Verify independent ownership transactions and their shared fetch count."""
    assert len({item["process_id"] for item in evidence}) == 2, (
        "Contention must involve independent processes"
    )
    assert all(item["process_id"] != os.getpid() for item in evidence), (
        "Both transactions must execute outside the parent process"
    )
    assert all(item["changed"] for item in evidence), (
        "Each owner must record its first acquisition of the shared pack"
    )
    assert sorted(item["owner"] for item in evidence) == ["codex", "goose"], (
        "Both requested native owners must return transaction evidence"
    )
    assert sum(item["fetches"] for item in evidence) == (lock_kind == "cache"), (
        "The cold shared cache fetches once; the fresh warm cache never fetches"
    )


def _assert_unchanged_repeats(requests: list[_WorkerRequest]) -> None:
    """Converge both real owners again without changes or another fetch."""
    for request in requests:
        repeated_module = GitModule()
        assert _converge(repeated_module, request)["changed"] is False, (
            f"The unchanged {request.owner} repeat must remain idempotent"
        )
        assert not any("fetch" in command for command in repeated_module.commands), (
            "Fresh repeat transactions must reuse the successful shared fetch"
        )


@pytest.mark.parametrize("lock_kind", ["cache", "destination", "distinct-caches"])
def test_spawned_agents_wait_for_shared_locks(
    tmp_path: Path, lock_kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Independent agents reuse caches and preserve ownership after contention."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    scenario = _prepare_scenario(tmp_path, lock_kind)
    alternate_cache = scenario.cache
    if lock_kind == "distinct-caches":
        alternate_cache = tmp_path / "goose-cache"
        spec = skill_repo_sources.normalize_repositories([scenario.url])[0]
        skill_repo_cache.resolve_repository(GitModule(), spec, alternate_cache, 300)
    context = multiprocessing.get_context("spawn")
    results = context.Queue()
    requests = [
        _WorkerRequest(
            owner,
            scenario.url,
            alternate_cache if owner == "goose" else scenario.cache,
            scenario.root,
            scenario.watched_lock,
            context.Event(),
            results,
        )
        for owner in ("codex", "goose")
    ]
    processes = [
        context.Process(target=_worker, args=(request,)) for request in requests
    ]
    operator = scenario.root / "operator" / "SKILL.md"
    before = _operator_snapshot(operator)
    try:
        _wait_for_native_contention(scenario, requests, processes)
        evidence = [results.get(timeout=30) for _ in processes]
        _join_completed_workers(processes)
        _assert_worker_results(evidence, lock_kind)
        _assert_complete_publication(scenario.root)
        assert _operator_snapshot(operator) == before, (
            "Shared transactions must preserve the unrelated operator-owned pack"
        )
        _assert_unchanged_repeats(requests)
    finally:
        _stop_owned_workers(processes)
        results.close()
        results.join_thread()
