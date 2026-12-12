"""Process-batching tests for ``git_attribute_info`` against real Git.

These tests describe the Git processes the module starts: one ``check-attr``
per compatible group, one ``rev-parse`` per repository, a bounded timing span
around each process, and a path list larger than a pipe buffer that must not
deadlock against Git's own output.
"""

from __future__ import annotations

import collections.abc as cabc
import subprocess
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    git_attribute_process as process,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    git_attribute_info,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    run_module,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.test_git_attribute_info import (
    _repository,
)

if typ.TYPE_CHECKING:
    import pytest

# Every Git process brackets itself, and the root check precedes the query, so
# one query produces these four events in this order. The pair is the contract:
# a start without a matching finish would hide a process that never returned.
EXPECTED_SPAN_EVENTS = [
    ("operation=rev-parse", "lifecycle=start"),
    ("operation=rev-parse", "lifecycle=finish"),
    ("operation=check-attr", "lifecycle=start"),
    ("operation=check-attr", "lifecycle=finish"),
]

# 2,000 paths of about 46 bytes put roughly 92 KiB on standard input and ask
# Git for about 100 KiB of output, so both pipes carry more than the 64 KiB a
# Linux pipe buffers. A process boundary that writes all of standard input
# before it reads anything would hang here rather than fail.
LARGE_BATCH_PATHS = [
    f"src/packages/package{index:05d}/module{index:05d}.rs" for index in range(2000)
]


def _span_events(stderr: str) -> list[list[str]]:
    """Return the observer's timing events in *stderr*, split into their fields."""
    return [
        line.split()
        for line in stderr.splitlines()
        if line.startswith("trace=ansible span=git-attribute-info")
    ]


def _record_processes(
    monkeypatch: pytest.MonkeyPatch,
) -> list[cabc.Sequence[str]]:
    """Record each argument vector while still running the real process.

    Returns
    -------
    list[cabc.Sequence[str]]
        Argument vectors the module attempted to run.
    """
    calls: list[cabc.Sequence[str]] = []
    original = subprocess.run

    def counting_run(
        argv: cabc.Sequence[str], /, **options: object
    ) -> subprocess.CompletedProcess[bytes]:
        """Record each process boundary call before delegating to Python."""
        calls.append(argv)
        return original(argv, check=options.pop("check", False), **options)

    runner = process.GitRunner(executor=counting_run)
    monkeypatch.setattr(git_attribute_info, "_default_runner", lambda: runner)
    return calls


def test_git_attribute_info_runs_one_process_per_compatible_group(
    git_config_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three groups produce three Git processes and no per-path processes."""
    repository = _repository(tmp_path / "repo", ["a.rs", "b.rs", "c.rs"])
    _repository(tmp_path / "elsewhere", ["a.rs"])
    calls = _record_processes(monkeypatch)

    result = run_module(
        git_attribute_info,
        {
            "queries": [
                {
                    "id": "first",
                    "repository": str(repository),
                    "paths": ["a.rs"],
                    "attributes": ["merge"],
                },
                {
                    "id": "second",
                    "repository": str(repository),
                    "paths": ["b.rs"],
                    "attributes": ["merge"],
                },
                {
                    "id": "third",
                    "repository": str(repository),
                    "paths": ["c.rs"],
                    "attributes": ["diff"],
                },
                {
                    "id": "fourth",
                    "repository": str(tmp_path / "elsewhere"),
                    "paths": ["a.rs"],
                    "attributes": ["merge"],
                },
            ]
        },
    )

    observations = result["observations"]
    queries = [call for call in calls if "check-attr" in call]
    validations = [call for call in calls if "rev-parse" in call]
    assert len(queries) == 3, f"expected one query per group, got {calls!r}"
    assert len(validations) == 2, (
        f"expected one work-tree validation per repository, got {calls!r}"
    )
    assert all("-z" in call for call in queries), (
        "every process must use the NUL-delimited check-attr interface"
    )
    assert all(isinstance(call, (list, tuple)) for call in calls), (
        "the process boundary must receive an argument vector, not a shell string"
    )
    assert all("--stdin" in call and "a.rs" not in call for call in queries), (
        "paths must travel on standard input rather than in the argument vector"
    )
    assert [item["query"] for item in observations] == [
        "first",
        "second",
        "third",
        "fourth",
    ], "observations must keep caller order across groups"


def test_git_attribute_info_brackets_each_process_with_a_timing_span(
    git_config_home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every Git process reports its own operation, outcome and duration."""
    repository = _repository(tmp_path / "repo", ["a.rs"])

    run_module(
        git_attribute_info,
        {
            "queries": [
                {
                    "id": "q",
                    "repository": str(repository),
                    "paths": ["a.rs"],
                    "attributes": ["merge"],
                }
            ]
        },
    )

    events = _span_events(capsys.readouterr().err)
    assert [(event[2], event[3]) for event in events] == EXPECTED_SPAN_EVENTS, (
        f"each process must bracket its own timing: {events}"
    )
    finishes = [event for event in events if event[3] == "lifecycle=finish"]
    assert all("duration_ms=" in " ".join(event) for event in finishes), (
        f"a finished span must carry its duration: {finishes}"
    )
    recorded = " ".join(" ".join(event) for event in events)
    assert str(repository) not in recorded, "no event may name the repository path"
    assert "a.rs" not in recorded, "no event may echo Git's output"


def test_a_batch_larger_than_a_pipe_buffer_returns_every_observation(
    git_config_home: Path, tmp_path: Path
) -> None:
    """A path list beyond a pipe buffer must not deadlock on Git's output."""
    repository = _repository(tmp_path / "repo")

    result = run_module(
        git_attribute_info,
        {
            "queries": [
                {
                    "id": "large",
                    "repository": str(repository),
                    "paths": LARGE_BATCH_PATHS,
                    "attributes": ["merge"],
                }
            ]
        },
    )

    observations = result["observations"]
    assert len(observations) == len(LARGE_BATCH_PATHS), (
        "every path in a large batch must keep its own observation"
    )
    assert {item["state"] for item in observations} == {"unspecified"}, (
        "no file of a large batch has an attributes entry"
    )
