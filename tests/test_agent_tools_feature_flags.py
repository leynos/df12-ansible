"""Exhaustive tests for agent_tools feature-flag gating.

This module treats the role task file as parsed YAML and checks representative
`when:` clauses across every permutation of the agent_tools feature flags.
It uses `test_yaml_task_utils` to locate tasks by name, then evaluates only the
feature-flag portions of each task's `when:` clauses while treating unrelated
runtime prerequisites as satisfied. The result is a deterministic guard against
missing or inverted feature-flag gates without needing to run a full Molecule
scenario for each flag combination.
"""

import collections.abc as cabc
import re
import typing as typ
from functools import cache
from pathlib import Path

import pytest
import yaml
from test_agent_tools_when_utils import has_when_flag
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENT_TOOLS_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/main.yml"
)
AGENT_TOOLS_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/defaults/main.yml"
)
AGENT_TOOLS_FEATURE_FLAGS = (
    "agent_tools_clone_remote_repos",
    "agent_tools_run_runtime_config",
    "agent_tools_install_context_pack",
    "agent_tools_configure_codex_features",
    "agent_tools_configure_factory_droid_runtime",
)


@cache
def _load_feature_flag_tasks() -> tuple[dict[str, object], ...]:
    """Return the parsed agent_tools task fixture shared by generated cases."""
    return tuple(load_yaml_tasks(AGENT_TOOLS_TASKS))


@pytest.fixture(autouse=True)
def _reset_feature_flag_task_cache() -> cabc.Iterator[None]:
    """Isolate cached mutable YAML task mappings between feature-flag tests."""
    _load_feature_flag_tasks.cache_clear()
    yield
    _load_feature_flag_tasks.cache_clear()


def _feature_flags_from_bits(bits: int) -> dict[str, bool]:
    """Return a feature-flag mapping for one flag permutation."""
    return {
        flag: bool(bits & (1 << index))
        for index, flag in enumerate(AGENT_TOOLS_FEATURE_FLAGS)
    }


def _feature_flag_clause_allows(
    clause: object, feature_flags: cabc.Mapping[str, bool]
) -> bool:
    """Return whether a when: clause allows the supplied feature-flag state."""
    clause_text = str(clause)
    results: list[bool] = []
    for flag, is_enabled in feature_flags.items():
        if re.search(rf"\bnot\s+{re.escape(flag)}\b", clause_text):
            results.append(not is_enabled)
        elif re.search(rf"\b{re.escape(flag)}\b", clause_text):
            results.append(is_enabled)
    return all(results)


def _task_runs_for_feature_flags(
    task: cabc.Mapping[str, object], feature_flags: cabc.Mapping[str, bool]
) -> bool:
    """Return whether a task's feature-flag clauses allow it to run."""
    match task.get("when", []):
        case str() as when:
            clauses: cabc.Sequence[object] = (when,)
        case [*clauses] | (*clauses,):
            pass
        case _:
            clauses = ()
    return all(_feature_flag_clause_allows(clause, feature_flags) for clause in clauses)


def _assert_representative_feature_flag_gates(bits: int) -> None:
    """Assert representative feature-flag gates for one flag permutation."""
    feature_flags = _feature_flags_from_bits(bits)
    tasks = list(_load_feature_flag_tasks())
    expected_task_states: tuple[tuple[str, bool], ...] = (
        (
            "Clone agent_tools public repositories",
            feature_flags["agent_tools_clone_remote_repos"],
        ),
        (
            "Configure Codex CLI MCP servers",
            feature_flags["agent_tools_run_runtime_config"],
        ),
        (
            "Ensure temporary installer directory exists",
            feature_flags["agent_tools_run_runtime_config"]
            and feature_flags["agent_tools_install_context_pack"],
        ),
        (
            "Download context_pack installer",
            feature_flags["agent_tools_run_runtime_config"]
            and feature_flags["agent_tools_install_context_pack"],
        ),
        (
            "Install context_pack tool",
            feature_flags["agent_tools_run_runtime_config"]
            and feature_flags["agent_tools_install_context_pack"],
        ),
        (
            "Report context_pack installation result",
            feature_flags["agent_tools_run_runtime_config"]
            and feature_flags["agent_tools_install_context_pack"],
        ),
        (
            "Enable Codex goals feature",
            feature_flags["agent_tools_run_runtime_config"]
            and feature_flags["agent_tools_configure_codex_features"],
        ),
        (
            "Ensure Factory Droid directory exists",
            feature_flags["agent_tools_configure_factory_droid_runtime"],
        ),
    )

    for task_name, should_run in expected_task_states:
        task = find_yaml_task(tasks, task_name)
        assert _task_runs_for_feature_flags(task, feature_flags) is should_run, (
            f"{task_name} gating mismatch for feature flags {feature_flags!r}"
        )


@pytest.mark.parametrize("bits", range(2 ** len(AGENT_TOOLS_FEATURE_FLAGS)))
def test_feature_flag_gating_invariants_cover_all_flag_combinations(
    bits: int,
) -> None:
    """Verify representative feature-flag gates across all flag permutations."""
    _assert_representative_feature_flag_gates(bits)


def _load_agent_tools_agents() -> list[dict[str, object]]:
    """Return the agent_tools_agents catalogue from defaults/main.yml."""
    defaults = yaml.safe_load(AGENT_TOOLS_DEFAULTS.read_text(encoding="utf-8"))
    assert isinstance(defaults, dict), "defaults/main.yml must contain a YAML mapping"
    return typ.cast("list[dict[str, object]]", defaults["agent_tools_agents"])


def _load_agent_tools_defaults() -> dict[str, object]:
    """Return the agent_tools role defaults as a parsed mapping."""
    defaults = yaml.safe_load(AGENT_TOOLS_DEFAULTS.read_text(encoding="utf-8"))
    assert isinstance(defaults, dict), "defaults/main.yml must contain a YAML mapping"
    return typ.cast("dict[str, object]", defaults)


def test_factory_droid_agent_entry_carries_droid_flags() -> None:
    """Verify the Factory Droid precomputed guard folds in the Droid runtime flags.

    Before the data-driven refactor each Factory Droid copy task carried its
    own `when:` clause referencing the role-level Droid install flag and
    `agent_tools_configure_factory_droid_runtime`. The catalogue entry now
    just points at the precomputed `agent_tools_factory_droid_enabled`
    sibling variable, so the multi-flag expression must live on sibling
    variables rather than being inlined in the catalogue.
    """
    defaults = _load_agent_tools_defaults()
    agents = typ.cast("list[dict[str, object]]", defaults["agent_tools_agents"])
    factory = next(
        (agent for agent in agents if agent["name"] == "factory_droid"), None
    )
    assert factory is not None, (
        "factory_droid agent entry must be present in the defaults role var"
    )

    assert factory["enabled"] == "{{ agent_tools_factory_droid_enabled }}", (
        "Factory Droid catalogue entry must reference the precomputed "
        "agent_tools_factory_droid_enabled variable rather than inlining "
        "the multi-flag expression"
    )
    requested = typ.cast("str", defaults["agent_tools_factory_droid_requested"])
    assert "agent_tools_install_droid" in requested, (
        "agent_tools_factory_droid_requested must reference agent_tools_install_droid "
        "so skill installation respects the Droid install switch"
    )
    assert "agent_tools_enable_droid_server" in requested, (
        "agent_tools_factory_droid_requested must reference "
        "agent_tools_enable_droid_server so server mode implies Droid install"
    )

    precomputed = typ.cast("str", defaults["agent_tools_factory_droid_enabled"])
    assert "agent_tools_factory_droid_requested" in precomputed, (
        "agent_tools_factory_droid_enabled must reference the precomputed "
        "Factory Droid requested-state variable"
    )
    assert "agent_tools_configure_factory_droid_runtime" in precomputed, (
        "agent_tools_factory_droid_enabled must reference "
        "agent_tools_configure_factory_droid_runtime"
    )


_SIMPLE_JINJA_REFERENCE = re.compile(
    r"^\{\{\s*[A-Za-z_][\w]*(?:\s*\|\s*default\([^)]+\)\s*\|\s*bool)?\s*\}\}$"
)


def _is_simple_enabled(value: object) -> bool:
    """Return whether an ``enabled`` value satisfies the catalogue schema."""
    match value:
        case bool():
            return True
        case str():
            return bool(_SIMPLE_JINJA_REFERENCE.fullmatch(value.strip()))
        case _:
            return False


def test_agent_tools_agents_catalogue_schema() -> None:
    """Verify every catalogue entry exposes the contract the role expects.

    The repository skill tasks read `name`, `skills_dir`, and
    `enabled` from each entry. Catching schema drift here keeps a typo in
    `defaults/main.yml` from silently turning into a skipped or misrouted
    agent at converge time. `enabled` is restricted to a bool literal or a
    single Jinja variable reference; multi-clause expressions belong on
    precomputed sibling variables so the catalogue reads as data, not as
    expression soup.
    """
    agents = _load_agent_tools_agents()
    assert isinstance(agents, list) and agents, (
        "agent_tools_agents must be a non-empty list"
    )
    seen_names: set[str] = set()
    required = {"name", "skills_dir", "enabled"}
    for index, entry in enumerate(agents):
        assert isinstance(entry, dict), f"agent_tools_agents[{index}] must be a mapping"
        missing = required - entry.keys()
        assert not missing, (
            f"agent_tools_agents[{index}] is missing required keys: {sorted(missing)}"
        )

        name = entry["name"]
        assert isinstance(name, str) and name, (
            f"agent_tools_agents[{index}].name must be a non-empty string"
        )
        assert name not in seen_names, f"agent_tools_agents has duplicate name {name!r}"
        seen_names.add(name)

        skills_dir = entry["skills_dir"]
        assert isinstance(skills_dir, str) and skills_dir, (
            f"agent_tools_agents[{index}].skills_dir must be a non-empty string"
        )

        enabled = entry["enabled"]
        assert _is_simple_enabled(enabled), (
            f"agent_tools_agents[{index}].enabled must be a bool literal or a "
            f"single Jinja variable reference (no and/or/not operators), "
            f"found {enabled!r}"
        )

        if "copy_allowed" in entry:
            copy_allowed = entry["copy_allowed"]
            assert _is_simple_enabled(copy_allowed), (
                f"agent_tools_agents[{index}].copy_allowed must be a bool "
                f"literal or a single Jinja variable reference, found "
                f"{copy_allowed!r}"
            )


def test_feature_flag_clone_remote_repos_only_gates_helper_checkout() -> None:
    """Keep the helper clone flag independent of repository skill publication."""
    tasks = list(_load_feature_flag_tasks())
    task = find_yaml_task(tasks, "Clone agent_tools public repositories")
    assert has_when_flag(task, "agent_tools_clone_remote_repos"), (
        "the helper checkout must be gated by agent_tools_clone_remote_repos"
    )
    defaults = _load_agent_tools_defaults()
    repositories = typ.cast(
        "list[dict[str, object]]", defaults["agent_tools_public_repositories"]
    )
    assert [repository["repo"] for repository in repositories] == [
        "https://github.com/leynos/agent-helper-scripts.git"
    ], "the clone flag must control only the active helper checkout"
    assert set(typ.cast("dict[str, object]", defaults["agent_tools_repos"])) == {
        "agent_helper"
    }, "checkout overrides must contain only the helper consumer"
    publication_tasks = [
        task for task in tasks if any(key.endswith("_skill_repos") for key in task)
    ]
    assert len(publication_tasks) == 6, (
        "the clone-flag boundary must cover all six repository adapters"
    )
    for publication in publication_tasks:
        assert not has_when_flag(publication, "agent_tools_clone_remote_repos"), (
            f"{publication['name']} must fetch its cache independently of helper clones"
        )


def test_feature_flag_run_runtime_config_gates_mcp_tasks() -> None:
    """Verify MCP and hook tasks are gated by agent_tools_run_runtime_config."""
    tasks = list(_load_feature_flag_tasks())
    task = find_yaml_task(tasks, "Configure Codex CLI MCP servers")
    assert has_when_flag(task, "agent_tools_run_runtime_config"), (
        "Codex MCP config must be gated by agent_tools_run_runtime_config"
    )


@pytest.mark.parametrize(
    ("flag_name", "task_name"),
    [
        pytest.param(
            "agent_tools_install_context_pack",
            "Ensure temporary installer directory exists",
            id="context-pack-create-directory",
        ),
        pytest.param(
            "agent_tools_install_context_pack",
            "Download context_pack installer",
            id="context-pack-download",
        ),
        pytest.param(
            "agent_tools_install_context_pack",
            "Install context_pack tool",
            id="context-pack-install",
        ),
        pytest.param(
            "agent_tools_install_context_pack",
            "Report context_pack installation result",
            id="context-pack-report",
        ),
        pytest.param(
            "agent_tools_configure_codex_features",
            "Enable Codex goals feature",
            id="codex-goals",
        ),
    ],
)
def test_enabled_feature_flags_gate_their_tasks(flag_name: str, task_name: str) -> None:
    """Verify every enabled feature flag gates its relevant tasks."""
    defaults = _load_agent_tools_defaults()
    tasks = list(_load_feature_flag_tasks())
    task = find_yaml_task(tasks, task_name)

    assert defaults[flag_name] is True, (
        f"{flag_name} must default to enabled for {task_name}"
    )
    assert has_when_flag(task, flag_name), f"{task_name} must be gated by {flag_name}"


def test_feature_flag_configure_factory_droid_runtime_gates_droid_tasks() -> None:
    """Verify Factory Droid tasks are gated by agent_tools_configure_factory_droid_runtime."""
    tasks = list(_load_feature_flag_tasks())
    task = find_yaml_task(tasks, "Ensure Factory Droid directory exists")
    assert has_when_flag(task, "agent_tools_configure_factory_droid_runtime"), (
        "Factory Droid directory creation must be gated by "
        "agent_tools_configure_factory_droid_runtime"
    )
