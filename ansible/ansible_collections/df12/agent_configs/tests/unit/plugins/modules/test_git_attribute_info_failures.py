"""Failure-path tests for the ``git_attribute_info`` process boundary.

Each test replaces one part of the boundary and asserts that the module fails
the task with an actionable message. None of these conditions may be reported
as an ``unspecified`` observation, because that would silently claim that no
attributes file matched.
"""

from __future__ import annotations

import collections.abc as cabc
import os
import subprocess
import typing as typ
from pathlib import Path

import pytest
from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    git_attribute_process as process,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    git_attribute_info,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_module_fails,
    run_module,
)

QUERY = {
    "id": "q",
    "repository": "/work",
    "paths": ["a.rs"],
    "attributes": ["merge"],
}

# Each call either returns Git's decoded process tuple or raises the launch
# failure the module must translate.
CannedOutcome = tuple[int, bytes, bytes] | OSError


def _install_process_boundary(
    monkeypatch: pytest.MonkeyPatch, outcomes: list[CannedOutcome]
) -> list[cabc.Sequence[str]]:
    """Replace the process boundary with one canned outcome per query call.

    The root check is answered separately, so an outcome always answers a
    ``check-attr`` call whatever the host filesystem happens to contain. The
    query repositories are synthetic paths, and one of them existing on the
    host must not shift the canned outcomes onto the root check.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Fixture used to replace the module's process boundary.
    outcomes : list[CannedOutcome]
        Each query's return tuple, or an exception instance to raise.

    Returns
    -------
    list[cabc.Sequence[str]]
        The argument vectors the module attempted to run.
    """
    calls: list[cabc.Sequence[str]] = []
    queries = 0

    def fake_run(
        argv: cabc.Sequence[str], /, **_kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        """Answer the root check, else return or raise the next outcome."""
        nonlocal queries
        calls.append(argv)
        if "rev-parse" in argv:
            root = argv[argv.index("-C") + 1]
            return subprocess.CompletedProcess(argv, 0, os.fsencode(root) + b"\n", b"")
        queries += 1
        outcome = outcomes[min(queries - 1, len(outcomes) - 1)]
        if isinstance(outcome, OSError):
            raise outcome
        return subprocess.CompletedProcess(argv, *outcome)

    runner = process.GitRunner(executor=fake_run)
    monkeypatch.setattr(git_attribute_info, "_default_runner", lambda: runner)
    return calls


def test_missing_git_fails_with_an_installation_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An absent executable must not look like an unset attribute."""

    def missing_git(self: AnsibleModule, name: str, *, required: bool = False) -> None:
        """Report that no Git executable was found."""

    monkeypatch.setattr(AnsibleModule, "get_bin_path", missing_git)

    assert_module_fails(git_attribute_info, {"queries": [QUERY]}, "git-unavailable")


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        ((1, b"", b"fatal: index unavailable\n"), "could not be queried"),
        ((128, b"", b"fatal: not a git repository\n"), "not a readable Git work tree"),
        ((0, b"a.rs\0merge\0weave", b""), "is not NUL-terminated"),
        ((0, b"a.rs\0merge\0", b""), "expected 1 records"),
        ((0, b"a.rs\0diff\0weave\0", b""), "echoed a different attribute"),
    ],
)
def test_process_outcomes_never_degrade_to_unspecified(
    monkeypatch: pytest.MonkeyPatch, outcome: tuple[int, bytes, bytes], message: str
) -> None:
    """Every unusable outcome fails the task with its own diagnostic."""
    _install_process_boundary(monkeypatch, [outcome])

    assert_module_fails(git_attribute_info, {"queries": [QUERY]}, message)


def test_launch_failure_names_the_repository(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An executable that cannot start is reported with its repository."""
    _install_process_boundary(monkeypatch, [OSError("No such file or directory")])

    assert_module_fails(git_attribute_info, {"queries": [QUERY]}, "git-launch-failed")


def test_a_launch_failure_still_closes_its_timing_span(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A process that never starts must still report how long it took to fail."""
    _install_process_boundary(monkeypatch, [OSError("No such file or directory")])

    assert_module_fails(git_attribute_info, {"queries": [QUERY]}, "git-launch-failed")

    # Only the failed query's span is the subject here; a root check for a
    # synthetic repository that happens to exist reports events of its own.
    events = [
        line
        for line in capsys.readouterr().err.splitlines()
        if line.startswith("trace=ansible span=git-attribute-info")
        and "operation=check-attr" in line
    ]
    assert [event.split()[3] for event in events] == [
        "lifecycle=start",
        "lifecycle=finish",
    ], f"a launch failure must still close its span: {events}"
    assert "outcome=launch-failed" in events[-1], (
        f"the finish event must name the launch failure: {events}"
    )


def test_a_later_group_failure_returns_no_partial_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first unusable group must stop the task, not publish earlier rows."""
    calls = _install_process_boundary(
        monkeypatch,
        [(0, b"a.rs\0merge\0set\0", b""), (1, b"", b"second group failed\n")],
    )
    queries = [
        QUERY,
        {
            "id": "second",
            "repository": "/other",
            "paths": ["b.rs"],
            "attributes": ["merge"],
        },
    ]

    with pytest.raises(AnsibleFailJsonError, match="second group failed") as exc:
        run_module(git_attribute_info, {"queries": queries})

    attribute_calls = [call for call in calls if "check-attr" in call]
    assert len(attribute_calls) == 2, (
        "the module must stop at the first failed group rather than continue"
    )
    payload = typ.cast("dict[str, object]", exc.value.args[0])
    assert "observations" not in payload, (
        "a failed batch must not publish the rows from a group that succeeded"
    )


def test_a_real_non_repository_fails(git_config_home: Path, tmp_path: Path) -> None:
    """An existing path that Git cannot resolve as a work tree is rejected."""
    plain = tmp_path / "plain"
    plain.mkdir()

    assert_module_fails(
        git_attribute_info,
        {"queries": [{**QUERY, "repository": str(plain)}]},
        "is not the root of a Git work tree",
    )


def _record_processes(monkeypatch: pytest.MonkeyPatch) -> list[cabc.Sequence[str]]:
    """Record each argument vector while still running the real process.

    Returns
    -------
    list[cabc.Sequence[str]]
        Argument vectors the module attempted to run.
    """
    calls: list[cabc.Sequence[str]] = []
    original = subprocess.run

    def recording_run(
        argv: cabc.Sequence[str], /, **options: object
    ) -> subprocess.CompletedProcess[bytes]:
        """Record the vector before delegating to the real process boundary."""
        calls.append(argv)
        return original(argv, check=options.pop("check", False), **options)

    runner = process.GitRunner(executor=recording_run)
    monkeypatch.setattr(git_attribute_info, "_default_runner", lambda: runner)
    return calls


@pytest.mark.parametrize("layout", ["bare", "nested-bare", "subdirectory"])
def test_a_path_that_is_not_a_work_tree_root_is_rejected_before_any_query(
    git_config_home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    layout: str,
) -> None:
    """A bare repository, a nested one and a subdirectory never reach check-attr."""
    repository = _layout_path(tmp_path, layout)

    calls = _record_processes(monkeypatch)

    assert_module_fails(
        git_attribute_info,
        {"queries": [{**QUERY, "repository": str(repository)}]},
        "is not the root of a Git work tree",
    )
    assert not [call for call in calls if "check-attr" in call], (
        "a rejected repository must be reported before any attribute query"
    )


def test_a_repository_redirected_by_core_worktree_is_rejected(
    git_config_home: Path, tmp_path: Path
) -> None:
    """Another directory's attributes must never be reported for the repository."""
    repository = tmp_path / "repo"
    repository.mkdir()
    subprocess.run(["git", "init", "--quiet", str(repository)], check=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / ".gitattributes").write_text(
        "a.rs merge=elsewhere\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "-C", str(repository), "config", "core.worktree", str(elsewhere)],
        check=True,
    )

    assert_module_fails(
        git_attribute_info,
        {"queries": [{**QUERY, "repository": str(repository)}]},
        "is not the root of a Git work tree",
    )


def test_a_work_tree_root_ending_in_a_newline_is_accepted(
    git_config_home: Path, tmp_path: Path
) -> None:
    """Git's one output terminator must not eat a newline from the path."""
    repository = tmp_path / "repo\n"
    repository.mkdir()
    subprocess.run(["git", "init", "--quiet", str(repository)], check=True)
    (repository / ".gitattributes").write_text("a.rs merge=tail\n", encoding="utf-8")

    result = run_module(
        git_attribute_info,
        {"queries": [{**QUERY, "repository": str(repository)}]},
    )

    observations = typ.cast("list[dict[str, str]]", result["observations"])
    assert observations[0]["value"] == "tail", (
        "a root whose name ends in a newline must still answer its query"
    )


def test_a_redirect_that_differs_only_by_a_trailing_newline_is_rejected(
    git_config_home: Path, tmp_path: Path
) -> None:
    """Only Git's own terminator may be removed from the reported root."""
    repository = tmp_path / "repo"
    repository.mkdir()
    subprocess.run(["git", "init", "--quiet", str(repository)], check=True)
    redirect = tmp_path / "repo\n"
    redirect.mkdir()
    subprocess.run(
        ["git", "-C", str(repository), "config", "core.worktree", str(redirect)],
        check=True,
    )

    assert_module_fails(
        git_attribute_info,
        {"queries": [{**QUERY, "repository": str(repository)}]},
        "is not the root of a Git work tree",
    )


def _layout_path(tmp_path: Path, layout: str) -> Path:
    """Create one rejected repository layout and return its path.

    Returns
    -------
    Path
        Bare repository, bare repository nested in a work tree, or work-tree
        subdirectory, according to *layout*.
    """
    match layout:
        case "bare":
            repository = tmp_path / "bare.git"
            subprocess.run(
                ["git", "init", "--quiet", "--bare", str(repository)], check=True
            )
        case "nested-bare":
            root = tmp_path / "repo"
            root.mkdir()
            subprocess.run(["git", "init", "--quiet", str(root)], check=True)
            repository = root / "vendor.git"
            subprocess.run(
                ["git", "init", "--quiet", "--bare", str(repository)], check=True
            )
        case _:
            root = tmp_path / "repo"
            root.mkdir()
            subprocess.run(["git", "init", "--quiet", str(root)], check=True)
            repository = root / "src"
            repository.mkdir()
    return repository
