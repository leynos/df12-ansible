"""Tests for the ``git check-attr`` process boundary.

The boundary owns three things the protocol module does not: the environment a
query runs under, the timing span wrapped around each process, and the message
a failed or unlaunchable process produces. Every test here drives the boundary
with a fake executor, so no Git process starts and the assertions describe the
boundary's own contract rather than Git's behaviour.
"""

from __future__ import annotations

import collections.abc as cabc
import io
import os
import subprocess
import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.git_attribute_process import (
    GIT_REPOSITORY_REDIRECTS,
    GitProcessError,
    GitRunner,
    describe_failure,
    query_environment,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.git_attributes import (
    AttributeGroup,
)

SPAN_PREFIX = "trace=ansible span=git-attribute-info"


def _group(
    *,
    paths: tuple[str, ...] = ("a.rs",),
    attributes: tuple[str, ...] = ("merge",),
    repository: str = "/work",
) -> AttributeGroup:
    """Return a one-query group over *paths* and *attributes*."""
    return AttributeGroup(
        repository=repository,
        attributes=attributes,
        slots=tuple(("q", path) for path in paths),
    )


def test_query_environment_removes_only_the_repository_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolution settings survive while the three location variables do not."""
    for name in GIT_REPOSITORY_REDIRECTS:
        monkeypatch.setenv(name, f"/redirected/{name}")
    monkeypatch.setenv("GIT_INDEX_FILE", "/alternate.index")
    monkeypatch.setenv("GIT_ATTR_SOURCE", "HEAD")

    environment = query_environment()

    assert not [name for name in GIT_REPOSITORY_REDIRECTS if name in environment], (
        "a redirect must never reach the query process"
    )
    assert environment["GIT_INDEX_FILE"] == "/alternate.index", (
        "an alternate index changes resolution, not the repository"
    )
    assert environment["GIT_ATTR_SOURCE"] == "HEAD", (
        "an attribute source changes resolution, not the repository"
    )
    assert "GIT_DIR" in os.environ, "the caller's environment must not be mutated"


def test_git_runner_gives_the_process_a_copied_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The executor sees the narrowed copy, never the process-global mapping."""
    recorded: dict[str, object] = {}

    def fake_run(
        argv: cabc.Sequence[str], /, **options: object
    ) -> subprocess.CompletedProcess[bytes]:
        """Record the keyword options the boundary passes to the process."""
        recorded.update(options)
        return subprocess.CompletedProcess(list(argv), 0, b"", b"")

    monkeypatch.setenv("GIT_WORK_TREE", "/redirected")
    runner = GitRunner(stream=io.StringIO(), executor=fake_run)

    runner(["/usr/bin/git", "rev-parse"], repository="/work")

    environment = typ.cast("dict[str, str]", recorded["env"])
    assert "GIT_WORK_TREE" not in environment, (
        "a repository redirect must not reach the process"
    )
    assert "PATH" in environment, (
        "the copy must keep the executable lookup Git depends on"
    )
    assert recorded["capture_output"] is True and recorded["check"] is False, (
        "the boundary must return raw output rather than raise or print it"
    )


def test_git_runner_brackets_its_process_with_a_timing_span() -> None:
    """One process reports its operation, outcome and elapsed milliseconds."""
    readings = iter([10.0, 10.25])
    stream = io.StringIO()
    runner = GitRunner(
        clock=lambda: next(readings),
        stream=stream,
        executor=lambda argv, /, **_options: subprocess.CompletedProcess(
            list(argv), 0, b"", b""
        ),
    )

    returncode, _stdout, _stderr = runner(
        ["/usr/bin/git", "-C", "/work", "check-attr", "--stdin", "-z", "merge"],
        repository="/work",
        data=b"a.rs\0",
    )

    events = [
        line.split()[2:]
        for line in stream.getvalue().splitlines()
        if line.startswith(SPAN_PREFIX)
    ]
    assert events == [
        ["operation=check-attr", "lifecycle=start"],
        [
            "operation=check-attr",
            "lifecycle=finish",
            "outcome=ok",
            "duration_ms=250",
        ],
    ], f"the span must bracket exactly one process: {events}"
    assert returncode == 0, "the boundary must return the process exit status"


def test_git_runner_closes_its_span_on_a_launch_failure() -> None:
    """A process that never starts still reports how long it took to fail."""

    def unavailable(
        _argv: cabc.Sequence[str], /, **_options: object
    ) -> subprocess.CompletedProcess[bytes]:
        """Report an executable that cannot start."""
        msg = "No such file or directory"
        raise OSError(msg)

    stream = io.StringIO()
    runner = GitRunner(
        clock=iter([1.0, 1.5]).__next__,
        stream=stream,
        executor=unavailable,
    )

    with pytest.raises(GitProcessError, match="git-launch-failed") as exc:
        runner(["/usr/bin/git", "check-attr"], repository="/work")

    assert "'/work'" in str(exc.value), (
        "the failure must name the repository the caller asked about"
    )
    events = stream.getvalue().splitlines()
    assert len(events) == 2, f"a launch failure must still close its span: {events}"
    assert "outcome=launch-failed" in events[-1], (
        f"the finish event must name the launch failure: {events[-1]!r}"
    )


def test_describe_failure_identifies_an_unreadable_work_tree() -> None:
    """Exit status 128 is reported as the repository problem it is."""
    group = _group(paths=("a.rs", "b.rs"), attributes=("merge", "diff"))

    message = describe_failure(group, 128, b"fatal: not a git repository\n")

    required = [
        "check-attr-failed",
        "'/work'",
        "is not a readable Git work tree",
        "'q'",
        "'merge', 'diff'",
        "rc=128",
        "fatal: not a git repository",
    ]
    missing = [part for part in required if part not in message]
    assert not missing, f"failure message must name {missing}: {message!r}"


def test_describe_failure_bounds_a_long_stderr_excerpt() -> None:
    """A noisy Git diagnostic is truncated so the failure stays actionable."""
    message = describe_failure(_group(), 1, "x" * 400)

    excerpt = message.rsplit(": ", 1)[-1]
    assert excerpt.endswith("..."), "a truncated excerpt must advertise itself"
    assert len(excerpt) == 300, f"the excerpt must stay bounded, got {len(excerpt)}"
    assert "could not be queried by git check-attr" in message, (
        "a non-128 failure must not be misreported as an unreadable work tree"
    )


def test_describe_failure_omits_an_unusable_stderr_value() -> None:
    """A missing or non-text stderr channel must not leave a dangling separator."""
    message = describe_failure(_group(), 1, None)

    assert message.endswith("(rc=1)"), (
        f"the message must end at the exit status: {message!r}"
    )
