"""Share the Codex configuration fixtures between the settings tests.

The example tests and the property tests run the same roles against the same
temporary home, so the home, the starting configuration and the harness live
here to keep each test module within the repository's size limit.
"""

from __future__ import annotations

import typing as typ

import pytest
from conftest import REPO_ROOT
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    from pathlib import Path

ROLE: typ.Final = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
)
# A budget the site did not choose, for tests that must leave it alone.
EXISTING_BUDGET: typ.Final = "project_doc_max_bytes = 8192\n"
CONFIG: typ.Final = """\
# Chosen by the owner.
model = "example-model"

[features]
goals = true

[mcp_servers.example]
command = "example"
"""


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """Return a home holding a Codex configuration and the helper checkout.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.

    Returns
    -------
    Path
        The home directory the roles are pointed at.
    """
    path = tmp_path / "owner"
    (path / ".codex").mkdir(parents=True)
    (path / ".codex/config.toml").write_text(CONFIG, encoding="utf-8")
    (path / ".claude").mkdir()
    helper = path / "git/agent-helper-scripts/notdeadyet"
    helper.parent.mkdir(parents=True)
    helper.write_text("#!/bin/sh\n", encoding="utf-8")
    return path


def harness_for(
    tmp_path: Path, role: str, tasks_from: str | None = None
) -> RoleHarness:
    """Return a harness with the native Jinja types the collections require.

    Parameters
    ----------
    tmp_path : Path
        Directory that holds the runner's files.
    role : str
        The ``df12.workstation`` role to run.
    tasks_from : str | None
        An optional task file inside the role.

    Returns
    -------
    RoleHarness
        A harness for the role.
    """
    return RoleHarness(
        tmp_path / "runner",
        f"df12.workstation.{role}",
        config=RoleHarnessConfig(
            collections_path=REPO_ROOT / "ansible/ansible_collections",
            extra_envvars={"ANSIBLE_JINJA2_NATIVE": "True"},
            tasks_from=tasks_from,
        ),
    )


def variables(home: Path, **overrides: object) -> dict[str, object]:
    """Return the host facts the roles read, with any *overrides*.

    Parameters
    ----------
    home : Path
        The temporary home.
    **overrides : object
        Role variables to add or replace.

    Returns
    -------
    dict[str, object]
        The variables for one converge.
    """
    return {"ansible_env": {"HOME": str(home)}, **overrides}


def read_config_bytes(home: Path) -> bytes:
    """Return the Codex configuration exactly as stored, line endings included.

    Parameters
    ----------
    home : Path
        The temporary home that holds the Codex configuration.

    Returns
    -------
    bytes
        The file's raw content.
    """
    return (home / ".codex/config.toml").read_bytes()


def read_config(home: Path) -> str:
    """Return the Codex configuration under *home*.

    Parameters
    ----------
    home : Path
        The temporary home.

    Returns
    -------
    str
        The text of ``~/.codex/config.toml``.
    """
    return (home / ".codex/config.toml").read_text(encoding="utf-8")
