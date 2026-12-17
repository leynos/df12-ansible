"""Run the role tasks that write Codex's own settings.

Codex refuses to start when a setting has the wrong type: the
project-instruction budget must be a number, and a tool-shell variable must be
text. It also ignores a top-level ``[env]`` table, with a warning in every
session. These tests run the roles against a temporary home and read back what
Codex would.
"""

from __future__ import annotations

import tomllib
import typing as typ

import pytest
from conftest import REPO_ROOT
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    from pathlib import Path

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


def _harness(tmp_path: Path, role: str, tasks_from: str | None = None) -> RoleHarness:
    """Return a harness with the native Jinja types the collections require."""
    return RoleHarness(
        tmp_path / "runner",
        f"df12.workstation.{role}",
        config=RoleHarnessConfig(
            collections_path=REPO_ROOT / "ansible/ansible_collections",
            extra_envvars={"ANSIBLE_JINJA2_NATIVE": "True"},
            tasks_from=tasks_from,
        ),
    )


def _variables(home: Path, **overrides: object) -> dict[str, object]:
    """Return the host facts the roles read, with any *overrides*."""
    return {"ansible_env": {"HOME": str(home)}, **overrides}


def _read(home: Path) -> str:
    """Return the Codex configuration under *home*."""
    return (home / ".codex/config.toml").read_text(encoding="utf-8")


def test_the_budget_is_a_top_level_number_and_the_rest_survives(
    tmp_path: Path, home: Path
) -> None:
    """Codex reads the new limit, and every other setting stays as it was.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    """
    harness = _harness(tmp_path, "agent_tools", "codex_instruction_budget")

    harness.idempotence(_variables(home, agent_tools_codex_project_doc_max_bytes=65536))

    text = _read(home)
    document = tomllib.loads(text)
    assert document.pop("project_doc_max_bytes") == 65536, text
    assert document == tomllib.loads(CONFIG), "other settings survive"
    assert "# Chosen by the owner." in text, "comments survive"


def test_the_budget_is_unmanaged_by_default(tmp_path: Path, home: Path) -> None:
    """Without a site value the role leaves Codex's own limit alone.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    """
    harness = _harness(tmp_path, "agent_tools", "codex_instruction_budget")

    result = harness.converge(_variables(home))

    assert result.is_successful(), result
    assert _read(home) == CONFIG, "the file must not change"


def test_tool_shells_get_the_values_as_text_and_the_env_table_goes(
    tmp_path: Path, home: Path
) -> None:
    """The values move to the table Codex reads, and the ignored one goes.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    """
    (home / ".codex/config.toml").write_text(
        CONFIG
        + '\n[env]\nRUSTC_HEARTBEAT_SECS = 45\nSCCACHE_CACHE_SIZE = "120G"\n'
        + '\n[shell_environment_policy.set]\nMOLD_JOBS = "1"\n',
        encoding="utf-8",
    )

    _harness(tmp_path, "sccache_user").idempotence(_variables(home))

    text = _read(home)
    document = tomllib.loads(text)
    policy = document.pop("shell_environment_policy")
    assert document == tomllib.loads(CONFIG), "env goes and nothing else does"
    expected = {
        "MOLD_JOBS": "1",
        "RUSTC_WRAPPER": f"{home}/.local/bin/notdeadyet",
        "RUSTC_HEARTBEAT_SECS": "45",
        "SCCACHE_DIR": f"{home}/.cache/sccache",
        "SCCACHE_CACHE_SIZE": "120G",
    }
    assert policy == {"set": expected}, text


def test_the_wrapper_stays_with_its_other_writer(tmp_path: Path, home: Path) -> None:
    """A role that owns RUSTC_WRAPPER keeps it, and the old table still goes.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    """
    config = home / ".codex/config.toml"
    config.write_text(CONFIG + '\n[env]\nOLD = "1"\n', encoding="utf-8")

    result = _harness(tmp_path, "sccache_user").converge(
        _variables(home, sccache_user_manages_rustc_wrapper=False)
    )

    assert result.is_successful(), result
    document = tomllib.loads(_read(home))
    policy_set = document["shell_environment_policy"]["set"]
    assert "RUSTC_WRAPPER" not in policy_set, "another role writes this key"
    assert "env" not in document, document
