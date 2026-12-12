"""Exercise the Dafny role's production post-install verification tasks."""

import json
import sys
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
VERIFICATION_TASK_NAMES = (
    "Check installed Dafny executable",
    "Assert Dafny global tool is executable",
    "Confirm the installed Dafny reports its version",
    "Extract the post-install Dafny version token",
    "Assert the installed Dafny matches the pinned version",
)
PINNED_VERSION = "4.11.0"


def _verification_harness(
    tmp_path: Path, *, reported_version: str
) -> tuple[RoleHarness, Path, Path]:
    """Build a disposable role from the production verification tasks."""
    collection_root = tmp_path / "ansible_collections"
    tasks_dir = collection_root / "dev_env_rocky_tests/role_harness/roles/dafny/tasks"
    tasks_dir.mkdir(parents=True)
    production_tasks = load_yaml_tasks(DAFNY_TASKS)
    selected_tasks = [
        task for task in production_tasks if task.get("name") in VERIFICATION_TASK_NAMES
    ]
    selected_names = tuple(task["name"] for task in selected_tasks)
    assert selected_names == VERIFICATION_TASK_NAMES, (
        "the harness must execute the complete production verification boundary"
    )
    (tasks_dir / "main.yml").write_text(
        yaml.safe_dump(selected_tasks, sort_keys=False), encoding="utf-8"
    )

    executable = tmp_path / "dotnet-tools/dafny"
    executable.parent.mkdir()
    invocation_log = tmp_path / "dafny-invocations.jsonl"
    executable.write_text(
        f"""#!{sys.executable}
import json
import pathlib
import sys

with pathlib.Path({str(invocation_log)!r}).open('a', encoding='utf-8') as stream:
    stream.write(json.dumps(sys.argv[1:]) + '\\n')
print({reported_version!r})
""",
        encoding="utf-8",
    )
    executable.chmod(0o755)

    harness = RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.dafny",
        config=RoleHarnessConfig(collections_path=collection_root, repo_root=tmp_path),
    )
    return harness, executable, invocation_log


def _role_variables(executable: Path) -> dict[str, object]:
    """Return only the production role inputs needed by verification tasks."""
    return {
        "dafny_executable_path": str(executable),
        "dafny_version": PINNED_VERSION,
    }


@pytest.mark.parametrize(
    ("reported_version", "should_succeed"),
    [(PINNED_VERSION, True), ("4.10.0", False)],
    ids=["pinned-version", "wrong-version"],
)
def test_normal_verification_accepts_pinned_and_rejects_wrong_version(
    tmp_path: Path, reported_version: str, should_succeed: bool
) -> None:
    """Normal deployment must enforce the pinned version after probing.

    Parameters
    ----------
    tmp_path : Path
        Isolated collection, executable fixture and ansible-runner state.
    reported_version : str
        Version printed by the disposable Dafny executable.
    should_succeed : bool
        Whether the production assertion should accept the reported version.
    """
    harness, executable, invocation_log = _verification_harness(
        tmp_path, reported_version=reported_version
    )
    result = harness.converge(_role_variables(executable))

    assert result.is_successful() is should_succeed, (
        f"production verification returned {result} for {reported_version}"
    )
    assert result.failed_count == (0 if should_succeed else 1), (
        "the version assertion must be the only failed task"
    )
    calls = [
        json.loads(line)
        for line in invocation_log.read_text(encoding="utf-8").splitlines()
    ]
    assert calls == [["--version"]], (
        f"normal verification must invoke `dafny --version`, got {calls!r}"
    )


def test_check_mode_skips_post_install_probe_and_assertion_without_mutation(
    tmp_path: Path,
) -> None:
    """Check mode must not invoke or change the installed Dafny executable.

    Parameters
    ----------
    tmp_path : Path
        Isolated collection, executable fixture and ansible-runner state.
    """
    harness, executable, invocation_log = _verification_harness(
        tmp_path, reported_version="4.10.0"
    )
    before = executable.stat()
    contents_before = executable.read_bytes()
    result = harness.check(_role_variables(executable))
    after = executable.stat()

    assert result.is_successful(), (
        f"check mode must skip post-install assertions: {result}"
    )
    assert not invocation_log.exists(), (
        "the command module must skip execution in check mode"
    )
    assert executable.read_bytes() == contents_before, (
        "check mode must not rewrite the executable"
    )
    assert (after.st_mode, after.st_size, after.st_mtime_ns) == (
        before.st_mode,
        before.st_size,
        before.st_mtime_ns,
    ), "check mode must leave executable metadata unchanged"
