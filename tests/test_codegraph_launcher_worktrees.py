"""Worktree resolution tests for the managed CodeGraph launcher.

Run with::

    uv run pytest tests/test_codegraph_launcher_worktrees.py
"""

from __future__ import annotations

import os
import pathlib

import pytest
from agent_tools_fake_systemctl_factory import read_systemctl_calls
from codegraph_launcher_engine_utils import (
    configure_engine as _configure_engine,
)
from codegraph_launcher_engine_utils import (
    create_git_repository,
    create_linked_worktree,
    start_stand_in_engine,
    stop_stand_in_engine,
)
from codegraph_launcher_test_utils import (
    ENGINE_ATTACH_EVENT,
    JSON_RPC_INPUT,
    JSON_RPC_OUTPUT,
    MODE_ARGUMENTS,
    LauncherInvocation,
    create_launcher_harness,
    lody_workspace_path,
    read_engine_events,
    run_launcher,
)
from hypothesis import given, settings
from hypothesis import strategies as st

CATEGORY_INVALID_WORKSPACE = "[codegraph-mcp-invalid-workspace]"


def _workspace_arguments(forms: list[str], workspace: str) -> tuple[str, ...]:
    """Expand generated workspace flag spellings into argv tokens."""
    selected_forms = {
        "long-pair": ("--workspace", workspace),
        "long-equals": ("--workspace=" + workspace,),
        "short-pair": ("-w", workspace),
        "short-concatenated": ("-w" + workspace,),
    }
    return tuple(argument for form in forms for argument in selected_forms[form])


def test_launcher_uses_worktree_root_from_nested_path_with_spaces(
    tmp_path: pathlib.Path,
) -> None:
    """A nested launch under a path with spaces attaches only its repo root."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "repo with spaces"))
    nested = repository / "src"
    engine = start_stand_in_engine(harness)
    try:
        _configure_engine(harness, engine)
        result = run_launcher(
            harness,
            LauncherInvocation(
                cwd=nested,
                arguments=MODE_ARGUMENTS,
                stdin=JSON_RPC_INPUT,
            ),
        )
        assert result.returncode == 0, result.stderr.decode()
        assert result.stdout == JSON_RPC_OUTPUT, (
            "The launcher must preserve the engine's JSON-RPC response bytes."
        )
        attaches = [
            event
            for event in read_engine_events(harness)
            if event["event"] == ENGINE_ATTACH_EVENT
        ]
        assert [event["workspace"] for event in attaches] == [str(repository)], (
            "A nested checkout launch must attach its owning repository root."
        )
        assert not harness.tripwire_log.exists(), (
            "A nested checkout launch must not execute an upstream wrapper."
        )
    finally:
        stop_stand_in_engine(engine)


def test_launcher_supports_linked_worktree_with_git_file_entry(
    tmp_path: pathlib.Path,
) -> None:
    """The root resolver accepts a linked worktree whose .git is a file."""
    harness = create_launcher_harness(tmp_path / "fixture")
    worktree = create_linked_worktree(
        lody_workspace_path(harness, "worktree paths") / "linked worktree"
    )
    engine = start_stand_in_engine(harness)
    try:
        _configure_engine(harness, engine)
        result = run_launcher(harness, LauncherInvocation(cwd=worktree / "src"))
        assert result.returncode == 0, result.stderr.decode()
        attaches = [
            event
            for event in read_engine_events(harness)
            if event["event"] == ENGINE_ATTACH_EVENT
        ]
        assert [event["workspace"] for event in attaches] == [str(worktree)], (
            "A linked worktree must attach its own top-level directory."
        )
        assert not harness.tripwire_log.exists(), (
            "A linked worktree launch must not execute an upstream wrapper."
        )
    finally:
        stop_stand_in_engine(engine)


def test_generated_nested_workspace_selections_keep_one_worktree_root(
    tmp_path: pathlib.Path,
) -> None:
    """Generated nested paths and repeated flag forms keep one Git scope."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(
        lody_workspace_path(harness, "workspace with spaces")
    )
    engine = start_stand_in_engine(harness)
    _configure_engine(harness, engine)

    @settings(max_examples=16, deadline=None)
    @given(
        parts=st.lists(
            st.text(
                alphabet="abcdefghijklmnopqrstuvwxyz0123456789 -_",
                min_size=1,
                max_size=12,
            ),
            min_size=1,
            max_size=5,
        ),
        forms=st.lists(
            st.sampled_from((
                "long-pair",
                "long-equals",
                "short-pair",
                "short-concatenated",
            )),
            min_size=1,
            max_size=3,
        ),
        relative=st.booleans(),
    )
    def assert_generated_worktree_scope(
        parts: list[str], forms: list[str], relative: bool
    ) -> None:
        """Run each generated selection through the managed client process."""
        nested = repository.joinpath(*parts)
        nested.mkdir(parents=True, exist_ok=True)
        workspace = os.path.relpath(repository, nested) if relative else str(repository)
        arguments = _workspace_arguments(forms, workspace)

        attach_count = sum(
            event["event"] == ENGINE_ATTACH_EVENT
            for event in read_engine_events(harness)
        )
        result = run_launcher(
            harness,
            LauncherInvocation(cwd=nested, arguments=arguments),
        )
        assert result.returncode == 0, result.stderr.decode()
        attaches = [
            event
            for event in read_engine_events(harness)
            if event["event"] == ENGINE_ATTACH_EVENT
        ]
        assert len(attaches) == attach_count + 1, (
            "every generated client must register exactly one workspace"
        )
        assert attaches[-1]["workspace"] == str(repository), (
            "repeated workspace spellings and generated nesting must resolve to "
            "the owning worktree root"
        )

    try:
        assert_generated_worktree_scope()
    finally:
        stop_stand_in_engine(engine)


def test_generated_distinct_workspace_selections_reject_before_connection(
    tmp_path: pathlib.Path,
) -> None:
    """Generated selections from a second repository fail before connection."""
    harness = create_launcher_harness(tmp_path / "fixture")
    invocation_root = create_git_repository(
        lody_workspace_path(harness, "invocation repository")
    )
    other_root = create_git_repository(
        lody_workspace_path(harness, "other repository with spaces")
    )

    @settings(max_examples=16, deadline=None)
    @given(
        parts=st.lists(
            st.text(
                alphabet="abcdefghijklmnopqrstuvwxyz0123456789 -_",
                min_size=1,
                max_size=12,
            ),
            min_size=1,
            max_size=5,
        ),
        forms=st.lists(
            st.sampled_from((
                "long-pair",
                "long-equals",
                "short-pair",
                "short-concatenated",
            )),
            min_size=1,
            max_size=3,
        ),
        relative=st.booleans(),
    )
    def assert_distinct_root_is_rejected(
        parts: list[str], forms: list[str], relative: bool
    ) -> None:
        """Reject normalized cross-repository selections before systemd."""
        nested = other_root.joinpath(*parts)
        nested.mkdir(parents=True, exist_ok=True)
        workspace = (
            os.path.relpath(nested, invocation_root) if relative else str(nested)
        )
        arguments = _workspace_arguments(forms, workspace)
        result = run_launcher(
            harness,
            LauncherInvocation(cwd=invocation_root, arguments=arguments),
        )
        stderr = result.stderr.decode("utf-8", errors="replace")

        assert result.returncode != 0, "cross-repository selection must fail"
        assert CATEGORY_INVALID_WORKSPACE in stderr, stderr
        assert "No CodeGraph client was started." in stderr, stderr
        assert result.stdout == b"", result.stdout
        assert read_systemctl_calls(harness.systemctl_log) == [], (
            "distinct worktree roots must be rejected before unit verification"
        )
        assert read_engine_events(harness) == [], (
            "distinct worktree roots must be rejected before socket connection"
        )
        assert not harness.tripwire_log.exists(), (
            "cross-repository selection must not execute an upstream launcher"
        )

    assert_distinct_root_is_rejected()


@pytest.mark.parametrize(
    "form",
    [
        pytest.param("long-pair", id="long-pair"),
        pytest.param("long-equals", id="long-equals"),
        pytest.param("short-pair", id="short-pair"),
        pytest.param("short-concatenated", id="short-concatenated"),
    ],
)
def test_explicit_workspace_forms_resolve_to_the_same_root(
    tmp_path: pathlib.Path,
    form: str,
) -> None:
    """All supported long and short workspace forms preserve spaced paths."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(
        lody_workspace_path(harness, "workspace with spaces")
    )
    cwd = repository / "src"
    value = str(repository)
    arguments = {
        "long-pair": ("--workspace", value),
        "long-equals": ("--workspace=" + value,),
        "short-pair": ("-w", value),
        "short-concatenated": ("-w" + value,),
    }[form]
    engine = start_stand_in_engine(harness)
    try:
        _configure_engine(harness, engine)
        result = run_launcher(harness, LauncherInvocation(cwd=cwd, arguments=arguments))
        assert result.returncode == 0, result.stderr.decode()
        attaches = [
            event
            for event in read_engine_events(harness)
            if event["event"] == ENGINE_ATTACH_EVENT
        ]
        assert [event["workspace"] for event in attaches] == [str(repository)], (
            f"Workspace form {form!r} must attach the resolved repository root."
        )
    finally:
        stop_stand_in_engine(engine)
