"""Run the role tasks that write Codex's own settings.

Codex refuses to start when a setting has the wrong type: the
project-instruction budget must be a number, and a tool-shell variable must be
text. It also ignores a top-level ``[env]`` table, with a warning in every
session. These tests run the roles against a temporary home and read back what
Codex would.
"""

from __future__ import annotations

import stat
import tomllib
import typing as typ

import pytest
import yaml
from codex_config_support import (
    CONFIG,
    EXISTING_BUDGET,
    ROLE,
    harness_for,
    read_config,
    read_config_bytes,
    variables,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

pytest_plugins = ("codex_config_support",)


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
    harness = harness_for(tmp_path, "agent_tools", "codex_instruction_budget")

    harness.idempotence(variables(home, agent_tools_codex_project_doc_max_bytes=65536))

    text = read_config(home)
    document = tomllib.loads(text)
    written = document.pop("project_doc_max_bytes")
    assert written == 65536, text
    assert type(written) is int, "Codex refuses a budget that is not an integer"
    assert document == tomllib.loads(CONFIG), "other settings survive"
    assert "# Chosen by the owner." in text, "comments survive"


@pytest.mark.parametrize("mode", [0o600, 0o644], ids=oct)
def test_the_budget_leaves_the_file_mode_alone(
    tmp_path: Path, home: Path, mode: int
) -> None:
    """The budget keeps the mode that the file's other writers chose.

    The MCP server modules publish this file as 0600. A budget task with a mode
    of its own would undo that and report a change on the next run.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    mode : int
        The mode the file has before the role runs.
    """
    config = home / ".codex/config.toml"
    config.chmod(mode)
    harness = harness_for(tmp_path, "agent_tools", "codex_instruction_budget")

    harness.idempotence(variables(home, agent_tools_codex_project_doc_max_bytes=65536))

    assert stat.S_IMODE(config.stat().st_mode) == mode, "the mode must not change"


def test_the_budget_is_unmanaged_by_default(tmp_path: Path, home: Path) -> None:
    """Without a site value the role leaves Codex's own limit alone.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    """
    harness = harness_for(tmp_path, "agent_tools", "codex_instruction_budget")

    result = harness.converge(variables(home))

    assert result.is_successful(), result
    assert read_config_bytes(home) == CONFIG.encode(), "the file must not change"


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

    harness_for(tmp_path, "sccache_user").idempotence(variables(home))

    text = read_config(home)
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

    result = harness_for(tmp_path, "sccache_user").converge(
        variables(home, sccache_user_manages_rustc_wrapper=False)
    )

    assert result.is_successful(), result
    document = tomllib.loads(read_config(home))
    policy_set = document["shell_environment_policy"]["set"]
    assert "RUSTC_WRAPPER" not in policy_set, "another role writes this key"
    assert "env" not in document, document


@pytest.mark.parametrize(
    ("head", "tail"),
    [
        ("", '\n[env]\nOLD = 1\nOTHER = "2"\n'),
        ('env = { OLD = 1, OTHER = "2" }\n', ""),
        ('env.OLD = 1\nenv.OTHER = "2"\n', ""),
        ("", "\n[env]\n" + "".join(f"KEY_{n} = {n}\n" for n in range(30))),
    ],
    ids=("header-table", "inline-table", "dotted-keys", "long-table"),
)
def test_every_spelling_of_the_ignored_env_table_goes(
    tmp_path: Path, home: Path, head: str, tail: str
) -> None:
    """The role removes the legacy table however the file wrote it.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    head : str
        Legacy settings written ahead of the first table, where an inline table
        or dotted keys are top-level.
    tail : str
        A legacy header table, appended after the other tables, including one
        longer than twenty lines.
    """
    (home / ".codex/config.toml").write_text(head + CONFIG + tail, encoding="utf-8")

    result = harness_for(tmp_path, "sccache_user").converge(variables(home))

    assert result.is_successful(), result
    document = tomllib.loads(read_config(home))
    assert "env" not in document, document
    document.pop("shell_environment_policy")
    assert document == tomllib.loads(CONFIG), "nothing else is removed"


@pytest.mark.parametrize("budget", [0, -1, -65536], ids=("zero", "minus-one", "large"))
def test_a_budget_of_zero_or_less_leaves_an_existing_budget_alone(
    tmp_path: Path, home: Path, budget: int
) -> None:
    """Turning management off must not delete or change what the file holds.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    budget : int
        A site budget that means "leave Codex's limit alone".
    """
    seed = f"{EXISTING_BUDGET}{CONFIG}"
    (home / ".codex/config.toml").write_text(seed, encoding="utf-8")
    harness = harness_for(tmp_path, "agent_tools", "codex_instruction_budget")

    result = harness.converge(
        variables(home, agent_tools_codex_project_doc_max_bytes=budget)
    )

    assert result.is_successful(), result
    assert read_config_bytes(home) == seed.encode(), "the whole file must be unchanged"


def test_a_user_env_table_beside_the_legacy_managed_block_is_handled(
    tmp_path: Path, home: Path
) -> None:
    """The file older releases left behind is valid for the role, and cleaned.

    A block between the ``# BEGIN`` and ``# END`` comments plus a table of the
    user's own makes two ``[env]`` tables, which is not valid TOML until the
    role removes the block. The role must still finish and leave no ``env``.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    """
    legacy = (
        '\n[env]\nMINE = "kept"\n'
        "\n# BEGIN ANSIBLE MANAGED BLOCK - sccache env\n"
        '[env]\nRUSTC_HEARTBEAT_SECS = "45"\n'
        "# END ANSIBLE MANAGED BLOCK - sccache env\n"
    )
    (home / ".codex/config.toml").write_text(CONFIG + legacy, encoding="utf-8")

    result = harness_for(tmp_path, "sccache_user").converge(variables(home))

    assert result.is_successful(), result
    text = read_config(home)
    assert "ANSIBLE MANAGED BLOCK" not in text, text
    document = tomllib.loads(text)
    assert "env" not in document, document
    document.pop("shell_environment_policy")
    assert document == tomllib.loads(CONFIG), "nothing else is removed"


def test_the_role_entry_point_runs_the_budget_task_unconditionally() -> None:
    """The role's own ``main.yml`` must import the budget task, ungated.

    The other budget tests start at ``codex_instruction_budget.yml``, so they
    would pass if ``main.yml`` stopped importing it. Running the whole role
    needs packages and services, so this reads the entry point instead. The
    task file keeps the gate on the budget itself, so the import adds none.
    """
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))
    imports = [
        task
        for task in tasks
        if task.get("ansible.builtin.import_tasks") == "codex_instruction_budget.yml"
    ]
    assert len(imports) == 1, "main.yml must import the budget task exactly once"
    gates = {"when", "tags", "loop", "with_items"} & imports[0].keys()
    assert not gates, f"the import must not be gated here: {sorted(gates)}"
    assert (ROLE / "tasks/codex_instruction_budget.yml").is_file(), "task file exists"
