"""Exercise infrastructure version probes and dry-run plans through Ansible.

The disposable role uses the production probe and planning tasks with only
their fixed executable path redirected into ``tmp_path``. The production
installer gate is retained, while its archive operations become a changed
recording task. This keeps the test away from the developer's installed tools.
"""

import copy
import sys
from pathlib import Path

import pytest
import yaml
from role_harness import RoleHarness, RoleHarnessConfig

ROLE_TASKS = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/infra_tools/tasks/main.yml"
)
PINNED_VERSIONS = {"TFLint": "0.63.1", "Conftest": "0.68.2"}


def _probe_tasks(tool: str, executable: Path) -> list[dict[str, object]]:
    """Select the production probe and plan with a disposable command path."""
    required_names = {
        f"Check the installed {tool} version",
        f"Report the planned {tool} installation",
        f"Install {tool} from a pinned, checksummed release",
    }
    optional_names = {
        f"Check whether the {tool} executable is present",
        f"Refuse an unreadable {tool} version during a dry run",
    }
    source = yaml.safe_load(ROLE_TASKS.read_text(encoding="utf-8"))
    tasks = [
        copy.deepcopy(task)
        for task in source
        if task.get("name") in required_names | optional_names
    ]
    assert required_names <= {task["name"] for task in tasks}, (
        f"the {tool} fixture must execute the production probe, plan and gate"
    )
    for task in tasks:
        if "ansible.builtin.stat" in task:
            task["ansible.builtin.stat"]["path"] = str(executable)
        if "ansible.builtin.command" in task:
            task["ansible.builtin.command"]["cmd"] = f"{executable} --version"
        if "block" in task:
            # Preserve the production `when` while replacing external archive
            # operations with one observable, local decision marker.
            task.pop("block")
            task.pop("always")
            task.pop("become")
            task["ansible.builtin.debug"] = {"msg": "fixture installer gate reached"}
            task["changed_when"] = True
    return tasks


def _harness(tmp_path: Path, tool: str, executable: Path) -> RoleHarness:
    """Run selected production tasks as a disposable collection role."""
    collections = tmp_path / "ansible_collections"
    tasks = collections / "dev_env_rocky_tests/role_harness/roles/infra_probe/tasks"
    tasks.mkdir(parents=True)
    (tasks / "main.yml").write_text(
        yaml.safe_dump(_probe_tasks(tool, executable)), encoding="utf-8"
    )
    return RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.infra_probe",
        config=RoleHarnessConfig(collections_path=collections, repo_root=tmp_path),
    )


def _executable(tmp_path: Path, tool: str, state: str) -> Path:
    """Create a deterministic installed-version probe where requested."""
    path = tmp_path / tool.lower()
    if state == "missing":
        return path
    version = (
        PINNED_VERSIONS[tool]
        if state in {"matching", "error_pinned_stdout"}
        else "0.1.0"
    )
    line = f"{tool} version {version}"
    match state:
        case "error":
            body = "sys.stderr.write('fixture version probe failed\\n')\nsys.exit(73)"
        case "error_pinned_stdout":
            body = (
                f"print({line!r})\n"
                "sys.stderr.write('fixture version probe failed\\n')\n"
                "sys.exit(73)"
            )
        case _:
            body = f"print({line!r})"
    path.write_text(f"#!{sys.executable}\nimport sys\n{body}\n", encoding="utf-8")
    path.chmod(0o644 if state == "nonexecutable" else 0o755)
    return path


@pytest.mark.parametrize("tool", ["TFLint", "Conftest"])
@pytest.mark.parametrize(
    "state",
    [
        "missing",
        "matching",
        "outdated",
        "error",
        "error_pinned_stdout",
        "nonexecutable",
    ],
)
@pytest.mark.parametrize("is_check_mode", [True, False], ids=["check", "normal"])
def test_infrastructure_probe_distinguishes_absence_from_errors(
    tmp_path: Path, tool: str, state: str, is_check_mode: bool
) -> None:
    """Dry runs plan missing or outdated tools, and expose probe failures.

    Parameters
    ----------
    tmp_path : Path
        Isolated role, executable and runner directory.
    tool : str
        TFLint or Conftest production task group.
    state : str
        Missing, matching, outdated, failed, failed with pinned stdout, or
        non-executable tool state.
    is_check_mode : bool
        Whether Ansible runs the selected tasks in check mode.
    """
    executable = _executable(tmp_path, tool, state)
    before = executable.read_bytes() if executable.exists() else None
    harness = _harness(tmp_path, tool, executable)
    key = tool.lower()
    run = harness.check if is_check_mode else harness.converge
    result = run({f"infra_tools_{key}_version": PINNED_VERSIONS[tool]})

    if is_check_mode and state in {
        "error",
        "error_pinned_stdout",
        "nonexecutable",
    }:
        assert not result.is_successful(), (
            f"an existing {tool} with a failed version probe cannot be planned"
        )
        assert result.failed_count > 0, (
            "the existing executable's failed version probe must fail the role"
        )
    else:
        assert result.is_successful(), f"{tool} {state} probe failed: {result}"
        if is_check_mode:
            assert result.changed_count == int(state in {"missing", "outdated"}), (
                "check mode must plan only missing or outdated executables"
            )
        else:
            assert result.changed_count == int(
                state in {"missing", "outdated", "error", "nonexecutable"}
            ), (
                "the production installer gate must repair absent, outdated, "
                "and failed-probe tools in normal mode"
            )

    after = executable.read_bytes() if executable.exists() else None
    assert after == before, "the probe and plan must never alter the executable"
