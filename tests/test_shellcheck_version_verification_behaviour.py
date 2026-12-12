"""Exercise ShellCheck's production version assertion through RoleHarness."""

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
SHELLCHECK_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/shellcheck/tasks/main.yml"
)
VERIFICATION_TASK_NAMES = (
    "Verify the installed ShellCheck reports its version",
    "Assert ShellCheck reports the pinned version",
)
PINNED_VERSION = "0.10.0"


def _harness(tmp_path: Path) -> RoleHarness:
    """Run the two production version tasks in a disposable collection role.

    Notes
    -----
    The task source is ``ansible/ansible_collections/df12/workstation/roles/shellcheck/tasks/main.yml``, copied
    into the disposable ``dev_env_rocky_tests.role_harness.shellcheck`` role,
    which asserts both version tasks are present in order before execution. A
    shared factory would hide the version-verification boundary under test.
    """
    collection_root = tmp_path / "ansible_collections"
    tasks_dir = (
        collection_root / "dev_env_rocky_tests/role_harness/roles/shellcheck/tasks"
    )
    tasks_dir.mkdir(parents=True)
    selected = [
        copy.deepcopy(task)
        for task in load_yaml_tasks(SHELLCHECK_TASKS)
        if task.get("name") in VERIFICATION_TASK_NAMES
    ]
    assert tuple(task["name"] for task in selected) == VERIFICATION_TASK_NAMES, (
        "the fixture must execute both production ShellCheck version tasks"
    )
    (tasks_dir / "main.yml").write_text(
        yaml.safe_dump(selected, sort_keys=False), encoding="utf-8"
    )
    return RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.shellcheck",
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
    for the requested ShellCheck task across every artefact run, which is the
    only per-task evidence a disposable-role run exposes. Promotion into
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


def _shellcheck_executable(tmp_path: Path, reported_version: str) -> tuple[Path, Path]:
    """Prepare an observable ShellCheck version command."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    invocation_log = tmp_path / "shellcheck-invocations.jsonl"
    executable = bin_dir / "shellcheck"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        f"with pathlib.Path({str(invocation_log)!r}).open('a') as stream:\n"
        "    stream.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        f"print('ShellCheck - shell script analysis tool\\nversion: {reported_version}')\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    return executable, invocation_log


def _assert_version_events(
    tmp_path: Path, invocation_log: Path, is_check_mode: bool, should_succeed: bool
) -> None:
    """Require the named production tasks to honour mode and version."""
    query_event, query_result = _task_result(
        tmp_path, "Verify the installed ShellCheck reports its version"
    )
    assertion_event, assertion_result = _task_result(
        tmp_path, "Assert ShellCheck reports the pinned version"
    )
    if is_check_mode:
        assert query_event == "runner_on_skipped", (
            "check mode must skip the version command"
        )
        assert assertion_event == "runner_on_skipped", (
            "check mode must skip the version assertion"
        )
        assert not invocation_log.exists(), "check mode must not execute ShellCheck"
    else:
        assert query_event == "runner_on_ok", (
            "normal mode must execute the version command"
        )
        assert query_result["rc"] == 0, (
            "the fake ShellCheck version command must succeed"
        )
        assert json.loads(invocation_log.read_text(encoding="utf-8")) == [
            "--version"
        ], "the role must invoke ShellCheck with --version"
        assert assertion_event == (
            "runner_on_ok" if should_succeed else "runner_on_failed"
        ), "the named production assertion must decide the normal run"
        if not should_succeed:
            assert "did not report the pinned version" in typ.cast(
                "str", assertion_result["msg"]
            ), "the named assertion must explain the wrong version"


@pytest.mark.parametrize(
    ("reported_version", "is_check_mode", "should_succeed"),
    [
        ("0.10.0", False, True),
        ("0.9.0", False, False),
        ("0.9.0", True, True),
    ],
    ids=["pinned-normal", "wrong-normal", "wrong-check"],
)
def test_shellcheck_version_assertion_enforces_normal_mode_only(
    tmp_path: Path,
    reported_version: str,
    is_check_mode: bool,
    should_succeed: bool,
) -> None:
    """The named production assertion rejects wrong versions after a real query.

    Parameters
    ----------
    tmp_path : Path
        Isolated production task copy, executable and runner state.
    reported_version : str
        Version reported by the disposable ShellCheck executable.
    is_check_mode : bool
        Whether the selected production tasks run in check mode.
    should_succeed : bool
        Expected outcome for the version and run mode.
    """
    executable, invocation_log = _shellcheck_executable(tmp_path, reported_version)
    bin_dir = executable.parent
    before = (executable.read_bytes(), executable.stat())
    harness = _harness(tmp_path)
    run = harness.check if is_check_mode else harness.converge
    result = run({
        "shellcheck_bin_dir": str(bin_dir),
        "shellcheck_version": PINNED_VERSION,
    })

    assert result.is_successful() is should_succeed, (
        f"ShellCheck version {reported_version} in check={is_check_mode}: {result}"
    )
    _assert_version_events(tmp_path, invocation_log, is_check_mode, should_succeed)
    current = executable.stat()
    assert executable.read_bytes() == before[0], (
        "version verification must not rewrite the fake executable"
    )
    assert (current.st_mode, current.st_size, current.st_mtime_ns) == (
        before[1].st_mode,
        before[1].st_size,
        before[1].st_mtime_ns,
    ), "version verification must not mutate the executable"
