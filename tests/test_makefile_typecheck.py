"""Run the real typecheck recipe to prevent silent collection coverage loss."""

from __future__ import annotations

import subprocess
from pathlib import Path

from coderabbit_cli_test_utils import REPO_ROOT
from makefile_python_paths import PYTHON_PATHS
from makefile_report import PUBLIC_VIEW
from test_makefile_fmt import (
    MakeRun,
    _fresh_log_path,
    _make_environment,
    _prepare_uv_alias,
    _recorded_invocations,
    _write_recorders,
)

COLLECTION_PATHS = (
    "ansible/ansible_collections/df12/agent_configs/plugins/modules",
    "ansible/ansible_collections/df12/agent_configs/plugins/module_utils",
    "ansible/ansible_collections/df12/agent_configs/plugins/doc_fragments",
    "ansible/ansible_collections/df12/packaging/plugins/modules",
    "ansible/ansible_collections/df12/packaging/plugins/module_utils",
)
PROPERTY_PATHS = (
    "ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_manage_custom_model_properties.py",
    "ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_manage_named_json_entry_properties.py",
)
# The diagnostics role's launchers and private modules reach the collection
# check through the same shared expectation the formatter contract holds.
LODY_DIAGNOSTICS_PATHS = tuple(
    path
    for path in PYTHON_PATHS
    if path.startswith(
        "ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/"
    )
)
CODEGRAPH_DAEMON_FIXTURE_PATHS = (
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_engine.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_catalogue.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_clients.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_diagnostics.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_down_state.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_history.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_inotify.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_journal.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_liveness.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_liveness_query.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_observation.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_owner.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_ownership.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_processes.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_procfs.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_queries.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_repositories.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_requests.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_scopes.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_support.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_systemd.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_timing.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/codegraph_fixture_watches.py",
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files/verify_failure_sequence.py",
)


def _subjects_after_scripts_search_path(command: tuple[str, ...]) -> tuple[str, ...]:
    """Return a ty check's subjects, after its repository scripts search path."""
    subjects = command[command.index("check") + 1 :]
    assert subjects[:2] == ("--extra-search-path", "scripts"), (
        "the collection check must resolve repository scripts"
    )
    return subjects[2:]


def _run_typecheck(
    tmp_path: Path, *, cwd: Path = REPO_ROOT
) -> list[tuple[str, tuple[str, ...]]]:
    """Run the real typecheck recipe with a recording ``uv``."""
    recorder = _write_recorders(tmp_path).ruff
    log_path = _fresh_log_path(tmp_path, "typecheck-commands")
    if cwd != REPO_ROOT:
        _prepare_uv_alias(tmp_path, recorder)
    result = subprocess.run(
        [
            "make",
            "--no-print-directory",
            *PUBLIC_VIEW,
            f"UV={recorder}",
            "typecheck",
        ],
        cwd=cwd,
        env=_make_environment(
            tmp_path,
            MakeRun(
                cwd=cwd,
                log_variable="MAKE_FMT_COMMAND_LOG",
                log_path=log_path,
                recorder=recorder,
            ),
        ),
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return _recorded_invocations(log_path)


def test_typecheck_executes_both_collection_production_trees(tmp_path: Path) -> None:
    """Production trees, fragments and properties reach the collection check."""
    commands = [arguments for _, arguments in _run_typecheck(tmp_path)]
    # The public half runs one check. The transitional rust-cleanup version
    # probe and package check belong to ``site.mk`` and are held by
    # ``tests/site/test_site_typecheck.py``.
    assert len(commands) == 1, "the public typecheck should invoke one command"
    # The collection lane runs through the locked BDD resolution, which is
    # the environment `make test` runs the same roots in. A second lane that
    # resolved ty's dependencies with `--with` would request its own
    # pytest-bdd beside the lock, so there is one lane and it reads the lock.
    collection_command = commands[0]
    assert "--locked" in collection_command, (
        "the collection typecheck lane must read the lock that `make test` runs "
        "under, not resolve beside it"
    )
    project_index = collection_command.index("--project")
    assert collection_command[project_index + 1].endswith("tools/molecule-bdd"), (
        "the locked lane must name the BDD project by absolute path rather "
        "than inherit the caller's working directory"
    )
    subjects = _subjects_after_scripts_search_path(collection_command)
    expected_subjects = (
        "tests",
        *COLLECTION_PATHS[:3],
        *PROPERTY_PATHS,
        *COLLECTION_PATHS[3:],
    )
    assert subjects[: len(expected_subjects)] == expected_subjects, (
        "the collection check should retain all five production trees and both properties in macro order"
    )
    assert subjects[-len(CODEGRAPH_DAEMON_FIXTURE_PATHS) :] == (
        *CODEGRAPH_DAEMON_FIXTURE_PATHS,
    ), "the typecheck recipe must include every CodeGraph service fixture"
    lody_start = subjects.index(LODY_DIAGNOSTICS_PATHS[0])
    lody_block = subjects[lody_start : lody_start + len(LODY_DIAGNOSTICS_PATHS)]
    assert lody_block == LODY_DIAGNOSTICS_PATHS, (
        "the typecheck recipe must include every Lody diagnostic path in order"
    )
