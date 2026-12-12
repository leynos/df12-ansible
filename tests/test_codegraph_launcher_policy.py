"""Workspace-policy tests for the managed CodeGraph launcher.

Run with::

    uv run pytest tests/test_codegraph_launcher_policy.py
"""

from __future__ import annotations

import dataclasses
import grp
import importlib.machinery
import importlib.util
import os
import pathlib
import sys
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

import pytest
from agent_tools_fake_systemctl_factory import read_systemctl_calls
from codegraph_launcher_engine_utils import (
    create_bare_repository,
    create_git_repository,
)
from codegraph_launcher_test_utils import (
    EMPTY_WORKSPACE_ARGUMENTS,
    LAUNCHER_PATH,
    LauncherHarness,
    LauncherInvocation,
    create_launcher_harness,
    launcher_environment,
    lody_workspace_path,
    run_launcher,
)

CATEGORY_FORBIDDEN_ROOT = "[codegraph-mcp-forbidden-root]"
CATEGORY_OUTSIDE_WORKTREE = "[codegraph-mcp-outside-worktree]"
CATEGORY_INVALID_WORKSPACE = "[codegraph-mcp-invalid-workspace]"
CATEGORY_UNSUPPORTED_ARGUMENT = "[codegraph-mcp-unsupported-argument]"
CATEGORY_ENGINE_MODE = "[codegraph-mcp-engine-mode-required]"
SOCKET_ARGUMENTS = ("--socket", "unmanaged-engine.sock")
CHDIR_FAILURE_DETAIL = "fixture cannot enter worktree"


class _LauncherModule(typ.Protocol):
    """Subset of launcher exports exercised by root-policy tests."""

    LauncherError: type[BaseException]

    def _reject_forbidden_root(self, root: pathlib.Path) -> None:
        """Raise when a candidate root must not be indexed."""

    def _resolve_workspace(self, arguments: list[str]) -> pathlib.Path:
        """Resolve the invocation and explicit workspaces to one root."""

    def _enter_workspace(self, root: pathlib.Path) -> None:
        """Change to a worktree root after policy resolution succeeds."""


@dataclasses.dataclass(frozen=True, slots=True)
class RejectionExpectation:
    """Expected diagnostic and arguments for one launcher policy rejection.

    Parameters
    ----------
    category : str
        Stable stderr category required in the launcher diagnostic.
    arguments : tuple[str, ...], default=()
        Explicit workspace or unsupported arguments supplied to the launcher.
    environment : Mapping[str, str] | None, default=None
        Environment overrides for the launch attempt.
    path_fragment : str | None, default=None
        Optional path text that must appear in the diagnostic.
    """

    category: str
    arguments: tuple[str, ...] = ()
    environment: cabc.Mapping[str, str] | None = None
    path_fragment: str | None = None


def _run_and_check_rejection(
    harness: LauncherHarness,
    *,
    cwd: pathlib.Path,
    expectation: RejectionExpectation,
) -> None:
    """Assert that a policy failure is diagnostic and has no side effects."""
    result = run_launcher(
        harness,
        LauncherInvocation(cwd=cwd, arguments=expectation.arguments),
        environment=expectation.environment,
    )
    stderr = result.stderr.decode("utf-8", errors="replace")
    assert result.returncode != 0, result.stdout + result.stderr
    assert expectation.category in stderr, stderr
    if expectation.path_fragment is not None:
        assert expectation.path_fragment in stderr, stderr
    assert "No CodeGraph client was started." in stderr, stderr
    assert result.stdout == b"", result.stdout
    assert read_systemctl_calls(harness.systemctl_log) == [], (
        "Policy rejections must happen before managed-service verification."
    )
    assert not harness.tripwire_log.exists(), (
        "Policy rejections must not execute an upstream launcher."
    )


def _launcher_module() -> _LauncherModule:
    """Load the script module to test root rejection without touching '/'."""
    loader = importlib.machinery.SourceFileLoader(
        "managed_codegraph_launcher", str(LAUNCHER_PATH)
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None and spec.loader is not None, (
        "The launcher script must be importable for direct policy testing."
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return typ.cast("_LauncherModule", module)


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(EMPTY_WORKSPACE_ARGUMENTS[0], id="long-pair"),
        pytest.param(EMPTY_WORKSPACE_ARGUMENTS[1], id="long-equals"),
        pytest.param(EMPTY_WORKSPACE_ARGUMENTS[2], id="short-pair"),
    ],
)
def test_missing_workspace_values_are_rejected_before_connection(
    tmp_path: pathlib.Path,
    arguments: tuple[str, ...],
) -> None:
    """Every workspace spelling requires a non-empty path value."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    _run_and_check_rejection(
        harness,
        cwd=repository,
        expectation=RejectionExpectation(
            CATEGORY_INVALID_WORKSPACE,
            arguments=arguments,
            path_fragment="workspace",
        ),
    )


def test_bare_repository_is_rejected(tmp_path: pathlib.Path) -> None:
    """A bare repository cannot become an indexing root."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    bare_repository = create_bare_repository(
        lody_workspace_path(harness, "bare repository.git")
    )
    _run_and_check_rejection(
        harness,
        cwd=repository,
        expectation=RejectionExpectation(
            CATEGORY_OUTSIDE_WORKTREE,
            arguments=("--workspace", str(bare_repository)),
            path_fragment=str(bare_repository),
        ),
    )


def test_non_repository_and_git_metadata_directory_are_rejected(
    tmp_path: pathlib.Path,
) -> None:
    """A plain directory or Git metadata directory cannot be indexed."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    non_repository = tmp_path / "ordinary directory"
    non_repository.mkdir()
    _run_and_check_rejection(
        harness,
        cwd=non_repository,
        expectation=RejectionExpectation(
            CATEGORY_OUTSIDE_WORKTREE,
            path_fragment=str(non_repository),
        ),
    )
    _run_and_check_rejection(
        harness,
        cwd=repository / ".git",
        expectation=RejectionExpectation(
            CATEGORY_OUTSIDE_WORKTREE,
            path_fragment="metadata",
        ),
    )


def test_home_and_home_ancestor_repositories_are_rejected(
    tmp_path: pathlib.Path,
) -> None:
    """Git roots at home or above home are refused before socket access.

    This is a stricter rule than the Lody-tree gate and runs first, so a
    repository at home is reported as a forbidden root rather than as an
    unmanaged workspace.
    """
    home_harness = create_launcher_harness(tmp_path / "home-fixture")
    home_repository = create_git_repository(home_harness.home)
    _run_and_check_rejection(
        home_harness,
        cwd=home_repository,
        expectation=RejectionExpectation(
            CATEGORY_FORBIDDEN_ROOT,
            path_fragment=str(home_harness.home),
        ),
    )

    ancestor_root = tmp_path / "ancestor repository"
    ancestor_harness = create_launcher_harness(ancestor_root / "nested fixture")
    repository = create_git_repository(ancestor_root)
    _run_and_check_rejection(
        ancestor_harness,
        cwd=repository,
        expectation=RejectionExpectation(
            CATEGORY_FORBIDDEN_ROOT,
            path_fragment=str(repository),
        ),
    )


def test_filesystem_root_is_explicitly_forbidden_without_modifying_it(
    tmp_path: pathlib.Path,
) -> None:
    """The root-policy helper rejects '/' even when Git metadata is hypothetical."""
    harness = create_launcher_harness(tmp_path / "fixture")
    launcher = _launcher_module()
    assert "managed_codegraph_launcher" not in sys.modules, (
        "Loading the executable for a direct policy check must not leak a module."
    )
    with pytest.raises(launcher.LauncherError) as error:
        launcher._reject_forbidden_root(pathlib.Path("/"))
    assert CATEGORY_FORBIDDEN_ROOT in str(error.value), (
        "The filesystem root rejection needs the stable forbidden-root category."
    )
    assert not harness.tripwire_log.exists(), (
        "Direct root-policy validation must not execute a client."
    )


def test_worktree_chdir_failure_has_a_stable_workspace_diagnostic(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unenterable resolved root fails before connecting to the daemon."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    monkeypatch.setenv("HOME", str(harness.home))
    monkeypatch.chdir(repository)
    launcher = _launcher_module()
    # This in-process check loads the production modules, which read the home
    # from the password database and the shared group by name. Point both at
    # what the harness gives its subprocesses.
    lody_tree = sys.modules["codegraph_mcp.lody_tree"]
    monkeypatch.setattr(lody_tree, "_owner_home", lambda: harness.home)
    try:
        group_name = grp.getgrgid(repository.stat().st_gid).gr_name
    except KeyError:
        pytest.skip("the test GID has no group database entry")
    monkeypatch.setattr(lody_tree, "ENGINE_GROUP", group_name)

    def reject_chdir(_path: pathlib.Path) -> None:
        """Model a permission or removal race after Git resolves the root."""
        raise PermissionError(CHDIR_FAILURE_DETAIL)

    monkeypatch.setattr(os, "chdir", reject_chdir)
    root = launcher._resolve_workspace([])
    assert root == repository.resolve(), (
        "workspace resolution should return a root without changing process cwd"
    )
    with pytest.raises(launcher.LauncherError) as error:
        launcher._enter_workspace(root)

    assert CATEGORY_INVALID_WORKSPACE in str(error.value), (
        "a worktree transition failure must keep the stable invalid category"
    )
    assert "No CodeGraph client was started." in str(error.value), (
        "the diagnostic must say the client was not started"
    )


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(SOCKET_ARGUMENTS, id="socket-selection"),
        pytest.param(("--unknown-option",), id="unknown-option"),
    ],
)
def test_unsupported_arguments_are_rejected(
    tmp_path: pathlib.Path,
    arguments: tuple[str, ...],
) -> None:
    """Socket selection and unknown upstream options cannot bypass the guard."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    _run_and_check_rejection(
        harness,
        cwd=repository,
        expectation=RejectionExpectation(
            CATEGORY_UNSUPPORTED_ARGUMENT,
            arguments=arguments,
        ),
    )


def test_false_engine_mode_is_rejected(tmp_path: pathlib.Path) -> None:
    """The managed client refuses to enter upstream standalone mode."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    environment = launcher_environment(harness, {"CODEGRAPH_ENGINE": "0"})
    _run_and_check_rejection(
        harness,
        cwd=repository,
        expectation=RejectionExpectation(
            CATEGORY_ENGINE_MODE,
            environment=environment,
        ),
    )


def test_git_environment_overrides_cannot_accept_a_non_repository(
    tmp_path: pathlib.Path,
) -> None:
    """Git directory, worktree and config overrides are scrubbed for policy."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(
        lody_workspace_path(harness, "unrelated repository")
    )
    non_repository = tmp_path / "not a repository"
    non_repository.mkdir()
    environment = launcher_environment(
        harness,
        {
            "GIT_DIR": str(repository / ".git"),
            "GIT_WORK_TREE": str(repository),
            "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "core.bare",
            "GIT_CONFIG_VALUE_0": "false",
            "GIT_CONFIG_KEY_1": "safe.directory",
            "GIT_CONFIG_VALUE_1": "*",
        },
    )
    _run_and_check_rejection(
        harness,
        cwd=non_repository,
        expectation=RejectionExpectation(
            CATEGORY_OUTSIDE_WORKTREE,
            environment=environment,
            path_fragment=str(non_repository),
        ),
    )


def test_distinct_workspace_roots_are_rejected(tmp_path: pathlib.Path) -> None:
    """The wrapper's prepended cwd cannot be combined with another repository."""
    harness = create_launcher_harness(tmp_path / "fixture")
    first = create_git_repository(lody_workspace_path(harness, "first workspace"))
    second = create_git_repository(lody_workspace_path(harness, "second workspace"))
    _run_and_check_rejection(
        harness,
        cwd=first,
        expectation=RejectionExpectation(
            CATEGORY_INVALID_WORKSPACE,
            arguments=("--workspace", str(second)),
            path_fragment=str(second),
        ),
    )
