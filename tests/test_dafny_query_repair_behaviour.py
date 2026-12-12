"""Exercise Dafny's production version query and repair assertion boundaries."""

import copy
import json
import sys
import typing as typ
from pathlib import Path

import pytest
import yaml
from role_harness import RoleHarness, RoleHarnessConfig
from test_yaml_task_utils import load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
DAFNY_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/dafny/tasks/main.yml"
)
PINNED_VERSION = "4.11.0"
PLANNING_TASK_NAMES = (
    "Check whether the Dafny global-tool executable exists",
    "Query installed Dafny version",
    "Extract the installed Dafny version token",
    "Decide whether Dafny installation is required",
    "Report Dafny installation state",
    "Ensure the pinned Dafny global tool is installed",
    "Update Dafny to the pinned .NET global-tool version",
    "Assert the Dafny version repair succeeded",
)
REPAIR_TASK_NAMES = PLANNING_TASK_NAMES[-2:]


def _harness(tmp_path: Path, task_names: tuple[str, ...]) -> RoleHarness:
    """Run only a named production Dafny task boundary in a disposable role.

    Notes
    -----
    The task source is ``ansible/ansible_collections/df12/workstation/roles/dafny/tasks/main.yml``, copied into the
    disposable ``dev_env_rocky_tests.role_harness.dafny`` role, which asserts
    the requested task names and order before execution. A shared factory
    would hide which production Dafny boundary, the check-mode query or the
    repair assertion, a given test exercises.
    """
    collection_root = tmp_path / "ansible_collections"
    tasks_dir = collection_root / "dev_env_rocky_tests/role_harness/roles/dafny/tasks"
    tasks_dir.mkdir(parents=True)
    selected = [
        copy.deepcopy(task)
        for task in load_yaml_tasks(DAFNY_TASKS)
        if task.get("name") in task_names
    ]
    assert tuple(task["name"] for task in selected) == task_names, (
        "the fixture must execute the complete production Dafny boundary"
    )
    (tasks_dir / "main.yml").write_text(
        yaml.safe_dump(selected, sort_keys=False), encoding="utf-8"
    )
    return RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.dafny",
        config=RoleHarnessConfig(collections_path=collection_root, repo_root=tmp_path),
    )


def _task_result(tmp_path: Path, task_name: str) -> tuple[str, dict[str, object]]:
    """Read one named production task's outcome and module result.

    Notes
    -----
    Retrieval is deliberately module-private and reads ansible-runner's
    ``artifacts/*/job_events/*.json`` files directly. ADR-009 keeps those
    artefacts behind the harness adapter's typed ``RoleResult`` boundary, so
    only this module accepts the coupling needed to see a named production
    task's result. Each call requires exactly one OK, failed or skipped event
    for the requested Dafny task across every artefact run, which is the only
    per-task evidence a disposable-role run exposes. Promotion into
    ``role_harness`` becomes appropriate only after the adapter classifies
    named task outcomes into the typed result; until then a shared helper
    would spread the artefact coupling the ADR confines.
    """
    event_files = (tmp_path / "runner/_runner/artifacts").glob("*/job_events/*.json")
    matches = [
        event
        for path in event_files
        if (event := json.loads(path.read_text(encoding="utf-8"))).get("event")
        in {"runner_on_ok", "runner_on_failed", "runner_on_skipped"}
        and event.get("event_data", {}).get("task") == task_name
    ]
    assert len(matches) == 1, f"expected one result for {task_name}: {matches!r}"
    event = matches[0]
    event_data = typ.cast("dict[str, object]", event["event_data"])
    return typ.cast("str", event["event"]), typ.cast(
        "dict[str, object]", event_data.get("res", {})
    )


def _executable(tmp_path: Path, name: str, body: str) -> Path:
    """Write an isolated executable with the requested fixture behaviour."""
    path = tmp_path / "bin" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _file_state(path: Path) -> tuple[bytes, int, int, int]:
    """Snapshot one local fake executable for dry-run immutability checks."""
    metadata = path.stat()
    return path.read_bytes(), metadata.st_mode, metadata.st_size, metadata.st_mtime_ns


def _planning_executables(
    tmp_path: Path, reported_version: str
) -> tuple[Path, Path, Path, Path]:
    """Prepare observable Dafny and dotnet commands for dry-run planning."""
    invocation_log = tmp_path / "dafny-invocations.jsonl"
    dotnet_log = tmp_path / "dotnet-invocations.jsonl"
    executable = _executable(
        tmp_path,
        "dafny",
        f"import json, pathlib, sys\n"
        f"with pathlib.Path({str(invocation_log)!r}).open('a') as stream:\n"
        f"    stream.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        f"print({reported_version!r})",
    )
    dotnet = _executable(
        tmp_path,
        "dotnet",
        f"import json, pathlib, sys\n"
        f"with pathlib.Path({str(dotnet_log)!r}).open('a') as stream:\n"
        f"    stream.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "sys.exit(73)",
    )
    return executable, dotnet, invocation_log, dotnet_log


def _assert_queried_version(
    tmp_path: Path, invocation_log: Path, reported_version: str, expected_token: str
) -> None:
    """Require a real query and the version token from its literal output."""
    query_event, query_result = _task_result(tmp_path, "Query installed Dafny version")
    assert query_event == "runner_on_ok", "the query must execute in check mode"
    assert query_result["rc"] == 0, "the fixture query must succeed"
    assert query_result["stdout"] == reported_version, (
        "the real query must return the fixture's literal version"
    )
    assert json.loads(invocation_log.read_text(encoding="utf-8")) == ["--version"], (
        "the query must actually invoke the executable with --version"
    )
    _, token_result = _task_result(
        tmp_path, "Extract the installed Dafny version token"
    )
    token_facts = typ.cast("dict[str, object]", token_result["ansible_facts"])
    assert token_facts["dafny_installed_version"] == expected_token, (
        "the extracted token must come from the fixture's literal version"
    )


def _assert_dry_run_decision(tmp_path: Path, should_update: bool) -> None:
    """Require the independently seeded version to determine the plan."""
    _, decision_result = _task_result(
        tmp_path, "Decide whether Dafny installation is required"
    )
    decision_facts = typ.cast("dict[str, object]", decision_result["ansible_facts"])
    assert decision_facts["dafny_should_install"] is False, (
        "an existing executable must not be planned as a fresh install"
    )
    assert decision_facts["dafny_should_update"] is should_update, (
        "the update decision must match the independently seeded version"
    )
    _, plan_result = _task_result(tmp_path, "Report Dafny installation state")
    assert plan_result["changed"] is should_update, (
        "check mode must report a change only for the stale version"
    )


@pytest.mark.parametrize(
    ("reported_version", "expected_token", "should_update"),
    [
        ("Dafny 4.10.0.50000", "4.10.0.50000", True),
        ("Dafny 4.11.0.60312", "4.11.0.60312", False),
    ],
    ids=["stale", "pinned"],
)
def test_check_mode_queries_existing_dafny_before_planning(
    tmp_path: Path,
    reported_version: str,
    expected_token: str,
    should_update: bool,
) -> None:
    """An existing executable's real version query decides the dry-run plan.

    Parameters
    ----------
    tmp_path : Path
        Isolated production task copy, executables and runner state.
    reported_version : str
        Literal output from the disposable Dafny executable.
    expected_token : str
        Version token expected from that literal output.
    should_update : bool
        Expected update decision for the fixture's version.
    """
    executable, dotnet, invocation_log, dotnet_log = _planning_executables(
        tmp_path, reported_version
    )
    before = _file_state(executable)
    dotnet_before = _file_state(dotnet)
    harness = _harness(tmp_path, PLANNING_TASK_NAMES)
    result = harness.check({
        "dafny_executable_path": str(executable),
        "dafny_dotnet_path": str(dotnet),
        "dafny_dotnet_environment": {},
        "dafny_package_name": "dafny",
        "dafny_version": PINNED_VERSION,
    })

    assert result.is_successful(), f"Dafny dry-run plan failed: {result}"
    _assert_queried_version(tmp_path, invocation_log, reported_version, expected_token)
    _assert_dry_run_decision(tmp_path, should_update)
    assert not dotnet_log.exists(), "check mode must not install or update Dafny"
    assert _file_state(executable) == before, "check mode changed Dafny"
    assert _file_state(dotnet) == dotnet_before, "check mode changed dotnet"


def test_failed_dotnet_update_reaches_named_repair_assertion(tmp_path: Path) -> None:
    """A failed normal update must fail at Dafny's production repair assertion.

    Parameters
    ----------
    tmp_path : Path
        Isolated production task copy, fake dotnet and runner state.
    """
    invocation_log = tmp_path / "dotnet-invocations.jsonl"
    dotnet = _executable(
        tmp_path,
        "dotnet",
        f"import json, pathlib, sys\n"
        f"with pathlib.Path({str(invocation_log)!r}).open('a') as stream:\n"
        f"    stream.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "print('fixture update failed', file=sys.stderr)\nsys.exit(73)",
    )
    harness = _harness(tmp_path, REPAIR_TASK_NAMES)
    result = harness.converge({
        "dafny_should_install": False,
        "dafny_should_update": True,
        "dafny_dotnet_path": str(dotnet),
        "dafny_dotnet_environment": {},
        "dafny_package_name": "dafny",
        "dafny_version": PINNED_VERSION,
    })

    assert not result.is_successful(), "a failed dotnet update cannot be accepted"
    update_event, update_result = _task_result(
        tmp_path, "Update Dafny to the pinned .NET global-tool version"
    )
    assert update_event == "runner_on_ok", "failed_when:false must defer failure"
    assert update_result["rc"] == 73, (
        "the production update task must retain the fake dotnet failure code"
    )
    failure_event, failure_result = _task_result(
        tmp_path, "Assert the Dafny version repair succeeded"
    )
    assert failure_event == "runner_on_failed", "the named assertion must fail"
    assert "fixture update failed" in typ.cast("str", failure_result["msg"]), (
        "the repair assertion must report the underlying dotnet error"
    )
    assert json.loads(invocation_log.read_text(encoding="utf-8")) == [
        "tool",
        "update",
        "--global",
        "dafny",
        "--version",
        PINNED_VERSION,
    ], "the failing invocation must be the pinned global-tool update"
