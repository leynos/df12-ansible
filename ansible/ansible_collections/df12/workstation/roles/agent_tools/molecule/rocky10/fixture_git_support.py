"""Shared deterministic Git fixtures and repository verification support.

It also declares the subagent manifest and the subagent scripts that the
scenario's helper checkout holds (``SUBAGENT_MANIFEST`` and
``SUBAGENT_SCRIPTS``). ``prepare.yml`` copies the module to the instance, where
``fixture_git_repositories.py``, ``fixture_git_runner.py`` and
``verify_skill_git_fixtures.py`` import it.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import re
import shutil

# S404 is limited to this fixed-argv, shell-free Git executor.
import typing as typ

# Re-exporting the subprocess exception performs no command execution.
from subprocess import (  # ruff: ignore[suspicious-subprocess-import]
    CalledProcessError as CalledProcessError,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

FIXTURE_REPOSITORIES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "agent-helper-scripts",
        "skills",
        ("agent-helper-skill", "nextest", "vidai-mock"),
    ),
    ("git-donkey", "skill", ("git-donkey-worktrees",)),
    ("rust-skill", "skills", ("rust-skill",)),
    ("python-skill", "skills", ("python-skill",)),
    ("df12-documentation-skills", "skills", ("df12-documentation-skill",)),
    (
        "agent-browser",
        "skills",
        ("agent-browser", "browser-fixture-sibling"),
    ),
)
REGULAR_FILE_MODE = 0o644
EXECUTABLE_MODE = 0o755
PRIVATE_MODE = 0o700
GIT_REGULAR_FILE_MODE = "100644"
GIT_EXECUTABLE_MODE = "100755"
HELPER_EXECUTABLES = (
    "get-pr",
    "get-project",
    "markdownlint",
    "mdformat-all",
    "notdeadyet",
)
# Sources are staged without execute bits, so the installed modes are the
# role's own.
SUBAGENT_SCRIPTS: dict[str, bytes] = {
    "fixture-lib": b"fixture_message() { echo library-loaded; }\n",
    "fixture-script": (
        b"#!/usr/bin/env bash\n"
        b'. "$(dirname "${BASH_SOURCE[0]}")/fixture-lib"\n'
        b"fixture_message\n"
    ),
}
SUBAGENT_MANIFEST = b"""\
agent_tools_subagent_scripts:
  - name: fixture-lib
    kind: library
  - name: fixture-script
  - name: fixture-retired
    state: absent
agent_tools_subagents:
  - name: mcp-probe
    description: Probe derived Claude MCP tool grants in Molecule.
    instructions: |
      Confirm the rendered allowlist includes each declared MCP server.
    providers:
      claude:
        enabled: true
        scope: user
        tools:
          - Read
          - Grep
        extra_frontmatter:
          mcpServers:
            - context_pack
            - codegraph:
                command: codegraph-mcp
"""
BINARY_FIXTURE = bytes((0, 1, 2, 127, 128, 255))
EXECUTABLE_FIXTURE = b"#!/bin/sh\nprintf '%s\\n' 'agent-tools-fixture'\n"
MANIFEST_VERSION = 1


def resolve_fixture_git_binary() -> str:
    """Resolve the system Git executable used by both fixture operations.

    Returns
    -------
    str
        Absolute path to Git found only under ``/usr/bin`` or ``/bin``.

    Raises
    ------
    FileNotFoundError
        If Git is unavailable in the constrained system lookup path.
    """
    git_binary = shutil.which("git", path="/usr/bin:/bin")
    if git_binary is None:
        message = "Git was not found in /usr/bin or /bin"
        raise FileNotFoundError(message)
    return git_binary


def fixture_git_environment() -> dict[str, str]:
    """Create an isolated environment for local Git fixture operations.

    Returns
    -------
    dict of str to str
        Environment with injected Git routing and credentials removed, fixed
        fixture author dates, and a constrained Git lookup path.

    Notes
    -----
    Used only by local disposable-host subprocesses, this mapping does not
    alter operator or repository Git configuration.
    """
    environment = os.environ.copy()
    for key in list(environment):
        if key.startswith("GIT_") or key in {
            "GH_TOKEN",
            "GITHUB_TOKEN",
            "BASH_ENV",
        }:
            environment.pop(key)
    environment.update({
        "PATH": "/usr/bin:/bin",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "Agent Tools Molecule Fixture",
        "GIT_AUTHOR_EMAIL": "agent-tools-fixture@example.invalid",
        "GIT_COMMITTER_NAME": "Agent Tools Molecule Fixture",
        "GIT_COMMITTER_EMAIL": "agent-tools-fixture@example.invalid",
        "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
        "GIT_TERMINAL_PROMPT": "0",
    })
    return environment


def expected_pack_files(name: str) -> dict[str, tuple[bytes, int]]:
    """Describe all fixture files and modes in one repository skill pack.

    Parameters
    ----------
    name : str
        Pack directory name used in the rendered marker and support file.

    Returns
    -------
    dict of str to tuple of bytes and int
        Relative paths mapped to exact bytes and POSIX modes shared by the
        builder and read-only verifier.
    """
    return {
        "SKILL.md": (
            f"# {name}\n\nCommitted Molecule fixture.\n".encode(),
            REGULAR_FILE_MODE,
        ),
        "references/fixture.md": (
            f"Supporting material for {name}.\n".encode(),
            REGULAR_FILE_MODE,
        ),
        "assets/fixture.bin": (BINARY_FIXTURE, REGULAR_FILE_MODE),
        "scripts/fixture.sh": (EXECUTABLE_FIXTURE, EXECUTABLE_MODE),
    }


def require(condition: object, message: str) -> None:
    """Raise a concise verification error when a fixture contract is false.

    Parameters
    ----------
    condition : object
        Value whose truthiness represents whether the assertion passed.
    message : str
        Diagnostic included in the raised error when the condition is false.

    Raises
    ------
    RuntimeError
        If ``condition`` is falsey.
    """
    if not condition:
        raise RuntimeError(message)


def slug(url: str) -> str:
    """Derive the basename-plus-URL-hash cache path used by the collection.

    Parameters
    ----------
    url : str
        Local fixture repository URL used as the cache identity.

    Returns
    -------
    str
        Sanitized repository basename with the normalized URL hash suffix.
    """
    normalized = url.rstrip("/").removesuffix(".git")
    basename = normalized.rsplit("/", 1)[-1]
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "-", basename).strip("-") or "repo"
    return f"{safe_name[:80]}-{hashlib.sha256(normalized.encode()).hexdigest()[:12]}"


def file_url(repository: Path) -> str:
    """Render the fixture URL passed to repository modules.

    Parameters
    ----------
    repository : pathlib.Path
        Local Git repository to expose through a ``file://`` URL.

    Returns
    -------
    str
        Absolute local file URL for the fixture repository.
    """
    return f"file://{repository}"


@dataclasses.dataclass(frozen=True, slots=True)
class PackSource:
    """Fixture source identity and resolved commit for one pack assertion.

    Attributes
    ----------
    layout, version, url, commit : str
        Skill root, requested ref, local source URL, and resolved commit,
        respectively.
    """

    layout: str
    version: str
    url: str
    commit: str


@dataclasses.dataclass(frozen=True, slots=True)
class PackExpectation:
    """Expected manifest entry and owner set for one installed pack.

    Attributes
    ----------
    name : str
        Installed skill-pack directory name.
    source : PackSource
        Repository identity and commit expected to supply the pack.
    entry : dict
        Expected serialized manifest entry for the pack.
    owners : tuple of str
        Agent identifiers expected to own the installed pack.
    """

    name: str
    source: PackSource
    entry: dict[str, typ.Any]
    owners: tuple[str, ...]


def expected_publications() -> dict[str, str]:
    """Map included pack names to fixture repository names.

    Returns
    -------
    dict of str to str
        Pack names mapped to their local source repository.
    """
    return {
        pack: repository
        for repository, _layout, packs in FIXTURE_REPOSITORIES
        for pack in packs
        if pack != "browser-fixture-sibling"
    }


def expected_native_roots(
    home: Path, all_packs: set[str]
) -> dict[str, tuple[Path, tuple[str, ...], set[str]]]:
    """Describe enabled fixture skill roots, owners, and publication scope.

    Parameters
    ----------
    home : pathlib.Path
        Disposable managed-user home containing the agent directories.
    all_packs : set of str
        Skill-pack names expected in each full-scope agent root.

    Returns
    -------
    dict of str to tuple
        Root names mapped to paths, owners, and published packs.
    """
    return {
        "shared": (home / ".agents" / "skills", ("codex", "goose"), all_packs),
        "claude": (home / ".claude" / "skills", ("claude",), all_packs),
        "cursor": (home / ".cursor" / "skills", ("cursor",), all_packs),
        "factory_droid": (
            home / ".factory" / "skills",
            ("factory_droid",),
            all_packs,
        ),
        "deepseek": (
            home / ".deepseek" / "skills",
            ("deepseek_tui",),
            {"agent-browser"},
        ),
    }
