"""Exercise infrastructure pin validation through the production tasks.

Each case copies one tool's production defaults and six top-level tasks into a
disposable role. Only the executable path is redirected and the archive
installer body becomes a local sentinel, so the production pin assertion runs
in both modes without downloading archives or touching installed tools.
"""

import copy
import dataclasses
import json
import sys
import typing as typ
from pathlib import Path

import pytest
import yaml
from role_harness import RoleHarness, RoleHarnessConfig
from test_yaml_task_utils import YamlTask, load_yaml_tasks, task_module

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/infra_tools"
ROLE_TASKS = ROLE_DIR / "tasks/main.yml"
ROLE_DEFAULTS = ROLE_DIR / "defaults/main.yml"
PINNED_VERSIONS = {"TFLint": "0.63.1", "Conftest": "0.68.2"}
CHECKSUM_FIELD = {"TFLint": "amd64", "Conftest": "x86_64"}
TERMINAL_EVENTS = frozenset({"runner_on_ok", "runner_on_failed", "runner_on_skipped"})
PIN_CASES = (
    "missing-architecture",
    "empty-checksum",
    "unsupported-default",
    "valid",
)
EXECUTABLE_STATES = ("missing", "outdated", "matching")

type ExecutableSnapshot = tuple[bytes, tuple[int, int, int]]


@dataclasses.dataclass(frozen=True, slots=True)
class PinValidationCase:
    """One pin metadata, executable state and runner mode combination."""

    pin_case: str
    executable_state: str
    is_check_mode: bool


_CASES = [
    pytest.param(
        PinValidationCase(pin_case, executable_state, is_check_mode),
        id=(f"{pin_case}-{executable_state}-{'check' if is_check_mode else 'normal'}"),
    )
    for pin_case in PIN_CASES
    for executable_state in EXECUTABLE_STATES
    for is_check_mode in (True, False)
]


def _task_names(tool: str) -> tuple[str, ...]:
    """Return the six production task names for *tool* in execution order."""
    return (
        f"Check whether the {tool} executable is present",
        f"Check the installed {tool} version",
        f"Refuse an unreadable {tool} version during a dry run",
        f"Assert a pinned {tool} build exists for this architecture",
        f"Report the planned {tool} installation",
        f"Install {tool} from a pinned, checksummed release",
    )


def _pin_inputs_task(tool: str) -> YamlTask:
    """Build a debug task recording the inputs without the checksum value."""
    key = tool.lower()
    msg = (
        "{{ {"
        "'architecture': ansible_architecture | default(''), "
        f"'checksum_length': infra_tools_{key}_checksum | default('') | length"
        "} | to_json }}"
    )
    return {
        "name": f"Record the {tool} pin inputs",
        "ansible.builtin.debug": {"msg": msg},
    }


def _sentinel_task(tool: str, marker: Path) -> YamlTask:
    """Build the local stand-in for the archive installation body."""
    return {
        "name": f"Run the {tool} installer sentinel",
        "ansible.builtin.copy": {
            "content": "installer reached\n",
            "dest": str(marker),
            "mode": "0644",
        },
    }


def _production_tasks(tool: str, executable: Path, marker: Path) -> list[YamlTask]:
    """Copy the production tasks, redirecting side effects into *executable*."""
    expected = _task_names(tool)
    selected = [
        copy.deepcopy(task)
        for task in load_yaml_tasks(ROLE_TASKS)
        if task.get("name") in expected
    ]
    assert tuple(task["name"] for task in selected) == expected, (
        "the production tasks must appear in their validated order"
    )
    for task in selected:
        if "ansible.builtin.stat" in task:
            task_module(task, "ansible.builtin.stat")["path"] = str(executable)
        elif "ansible.builtin.command" in task:
            # argv keeps a temporary path containing spaces as one argument.
            command = task_module(task, "ansible.builtin.command")
            command.pop("cmd")
            command["argv"] = [str(executable), "--version"]
        elif "block" in task:
            task.pop("block")
            task.pop("always", None)
            task.pop("become", None)
            task["block"] = [_sentinel_task(tool, marker)]
    guard_index = next(
        index for index, task in enumerate(selected) if task.get("name") == expected[3]
    )
    selected.insert(guard_index, _pin_inputs_task(tool))
    return selected


def _write_role(tmp_path: Path, tool: str, executable: Path, marker: Path) -> Path:
    """Write a disposable collection role from production tasks and defaults."""
    collections = tmp_path / "ansible_collections"
    role_dir = (
        collections
        / f"dev_env_rocky_tests/role_harness/roles/{tool.lower()}_pin_validation"
    )
    (role_dir / "defaults").mkdir(parents=True)
    (role_dir / "defaults/main.yml").write_text(
        ROLE_DEFAULTS.read_text(encoding="utf-8"), encoding="utf-8"
    )
    (role_dir / "tasks").mkdir()
    (role_dir / "tasks/main.yml").write_text(
        yaml.safe_dump(_production_tasks(tool, executable, marker), sort_keys=False),
        encoding="utf-8",
    )
    return collections


def _harness(
    tmp_path: Path, tool: str, executable: Path, marker: Path
) -> tuple[RoleHarness, Path]:
    """Return a fresh harness and its runner artefact directory."""
    collections = _write_role(tmp_path, tool, executable, marker)
    harness = RoleHarness(
        tmp_path / "runner",
        f"dev_env_rocky_tests.role_harness.{tool.lower()}_pin_validation",
        config=RoleHarnessConfig(collections_path=collections, repo_root=tmp_path),
    )
    return harness, tmp_path / "runner/_runner/artifacts"


def _executable(tmp_path: Path, tool: str, state: str) -> Path:
    """Create a deterministic installed-version probe where requested."""
    path = tmp_path / "bin" / tool.lower()
    path.parent.mkdir()
    if state == "missing":
        return path
    version = PINNED_VERSIONS[tool] if state == "matching" else "0.1.0"
    line = f"{tool} version {version}"
    path.write_text(f"#!{sys.executable}\nprint({line!r})\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _snapshot(path: Path) -> ExecutableSnapshot | None:
    """Return the executable's bytes and stable metadata, or ``None``."""
    if not path.exists():
        return None
    stat = path.stat()
    return path.read_bytes(), (stat.st_mode, stat.st_size, stat.st_mtime_ns)


def _pin_variables(tool: str, pin_case: str) -> dict[str, object]:
    """Return extra variables that select the requested pin metadata case."""
    key = tool.lower()
    match pin_case:
        case "missing-architecture":
            return {
                "ansible_architecture": "",
                f"infra_tools_{key}_checksums": {"": "sha256:" + "0" * 64},
            }
        case "empty-checksum":
            return {
                "ansible_architecture": "x86_64",
                f"infra_tools_{key}_checksums": {CHECKSUM_FIELD[tool]: ""},
            }
        case "unsupported-default":
            return {"ansible_architecture": "riscv64"}
        case _:
            return {"ansible_architecture": "x86_64"}


def _terminal_events(artifacts: Path, task_name: str) -> list[dict[str, object]]:
    """Return the terminal runner events recorded for one named task.

    Notes
    -----
    Retrieval is deliberately module-private and reads ansible-runner's
    ``artifacts/*/job_events/*.json`` files directly, as
    ``test_shellcheck_version_verification_behaviour.py`` does. ADR-009 keeps
    those artefacts behind the harness adapter's typed ``RoleResult``
    boundary, which reports only task counts and failure reasons; it exposes no
    per-task event. This suite needs exactly that, to prove the plan and the
    installer produced no event when validation failed. Promoting named-task
    outcomes into ``role_harness`` becomes appropriate only once the adapter
    classifies them into its typed result; until then a shared helper would
    spread the artefact coupling the ADR confines to one module per suite.
    """
    events = []
    for path in sorted(artifacts.glob("*/job_events/*.json")):
        event = typ.cast(
            "dict[str, object]", json.loads(path.read_text(encoding="utf-8"))
        )
        event_data = typ.cast("dict[str, object]", event.get("event_data") or {})
        if (
            event.get("event") in TERMINAL_EVENTS
            and event_data.get("task") == task_name
        ):
            events.append(event)
    return events


def _event_result(artifacts: Path, task_name: str) -> tuple[str, dict[str, object]]:
    """Return the single terminal event and module result for *task_name*."""
    events = _terminal_events(artifacts, task_name)
    assert len(events) == 1, f"expected one result for {task_name}: {events!r}"
    event = events[0]
    event_data = typ.cast("dict[str, object]", event["event_data"])
    return typ.cast("str", event["event"]), typ.cast(
        "dict[str, object]", event_data.get("res") or {}
    )


def _assert_not_executed(artifacts: Path, task_name: str) -> None:
    """Require *task_name* to be absent, or present only as a skip."""
    events = _terminal_events(artifacts, task_name)
    assert len(events) <= 1, f"expected at most one result for {task_name}"
    assert all(event.get("event") == "runner_on_skipped" for event in events), (
        f"{task_name} must not run in this state: {events!r}"
    )


def _pin_inputs(artifacts: Path, tool: str) -> dict[str, object]:
    """Return the recorded architecture and checksum length for *tool*."""
    event, result = _event_result(artifacts, f"Record the {tool} pin inputs")
    assert event == "runner_on_ok", "the pin inputs must be recorded first"
    return typ.cast("dict[str, object]", json.loads(typ.cast("str", result["msg"])))


def _assert_pin_inputs(pin_case: str, pin_inputs: dict[str, object]) -> None:
    """Verify the recorded metadata for the isolated and supported pin cases."""
    architecture = pin_inputs.get("architecture")
    checksum_length = pin_inputs.get("checksum_length")
    assert isinstance(architecture, str), "the architecture must be recorded"
    assert isinstance(checksum_length, int), "the checksum length must be recorded"
    match pin_case:
        case "missing-architecture":
            assert not architecture, "the architecture input must be missing"
            assert checksum_length > 0, "the isolated case needs a nonempty checksum"
        case "empty-checksum":
            assert architecture == "x86_64", "the mapped architecture must resolve"
            assert checksum_length == 0, "the isolated checksum must be empty"
        case "unsupported-default":
            assert architecture == "riscv64", "the unsupported input must be recorded"
            assert checksum_length == 0, "no pin may resolve for an unsupported host"
        case "valid":
            assert architecture == "x86_64", "the supported architecture must resolve"
            assert checksum_length > 0, "the supported checksum must be present"


def _assert_assertion_passed(artifacts: Path, tool: str) -> None:
    """Require the production pin assertion to pass."""
    event, _ = _event_result(
        artifacts, f"Assert a pinned {tool} build exists for this architecture"
    )
    assert event == "runner_on_ok", "a valid pin must pass the assertion"


def _assert_plan_reported(artifacts: Path, tool: str, marker: Path) -> None:
    """Require the dry-run plan to report a pending installation."""
    event, result = _event_result(artifacts, f"Report the planned {tool} installation")
    assert event == "runner_on_ok", "check mode must report the plan"
    assert result.get("changed") is True, "a planned installation is a change"
    _assert_not_executed(artifacts, f"Run the {tool} installer sentinel")
    assert not marker.exists(), "check mode must not install the tool"


def _assert_installer_ran(artifacts: Path, tool: str, marker: Path) -> None:
    """Require the sentinel installer to run and write its marker."""
    _assert_not_executed(artifacts, f"Report the planned {tool} installation")
    event, result = _event_result(artifacts, f"Run the {tool} installer sentinel")
    assert event == "runner_on_ok", "normal mode must run the installer"
    assert result.get("changed") is True, "the sentinel installer is a change"
    assert marker.read_text(encoding="utf-8") == "installer reached\n", (
        "the sentinel must write its marker"
    )


def _assert_skipped_state(artifacts: Path, tool: str, marker: Path) -> None:
    """Require validation, planning and installation to be skipped."""
    for task_name in (
        f"Assert a pinned {tool} build exists for this architecture",
        f"Report the planned {tool} installation",
        f"Run the {tool} installer sentinel",
    ):
        event, _ = _event_result(artifacts, task_name)
        assert event == "runner_on_skipped", f"{task_name} must be skipped"
    assert not marker.exists(), "a skipped installation must not write a marker"


def _assert_failed_validation(artifacts: Path, tool: str, architecture: str) -> None:
    """Require the pin diagnostic to fail before planning or installing."""
    event, result = _event_result(
        artifacts, f"Assert a pinned {tool} build exists for this architecture"
    )
    assert event == "runner_on_failed", "an invalid pin must fail the assertion"
    message = typ.cast("str", result.get("msg", ""))
    assert f"No pinned {tool} build or checksum for architecture" in message, (
        "the diagnostic must name the missing release pin"
    )
    assert f"'{architecture}'" in message, "the diagnostic must name the architecture"
    key = tool.lower()
    assert f"infra_tools_{key}_arch_map" in message, "the fix location must be named"
    assert f"infra_tools_{key}_checksums" in message, "the fix location must be named"
    for task_name in (
        f"Report the planned {tool} installation",
        f"Run the {tool} installer sentinel",
    ):
        _assert_not_executed(artifacts, task_name)


def _assert_untouched(executable: Path, before: ExecutableSnapshot | None) -> None:
    """Require the probe and assertion not to mutate the installed executable."""
    assert _snapshot(executable) == before, (
        "pin validation and planning must not mutate the executable"
    )


@pytest.mark.parametrize("tool", ["TFLint", "Conftest"])
@pytest.mark.parametrize("case", _CASES)
def test_pin_validation_gates_plan_and_installer(
    tmp_path: Path, tool: str, case: PinValidationCase
) -> None:
    """Invalid pins fail before planning; valid pins plan or install as before.

    Parameters
    ----------
    tmp_path : Path
        Isolated role, executable, marker and runner directory.
    tool : str
        Pinned infrastructure tool whose production tasks are exercised.
    case : PinValidationCase
        Metadata case, executable state and execution mode under test.
    """
    executable = _executable(tmp_path, tool, case.executable_state)
    before = _snapshot(executable)
    marker = tmp_path / f"{tool.lower()}-installer-marker"
    harness, artifacts = _harness(tmp_path, tool, executable, marker)
    run = harness.check if case.is_check_mode else harness.converge
    variables = _pin_variables(tool, case.pin_case)
    result = run(variables)

    _assert_pin_inputs(case.pin_case, _pin_inputs(artifacts, tool))
    needs_install = case.executable_state in {"missing", "outdated"}
    architecture = typ.cast("str", variables["ansible_architecture"])

    if case.pin_case == "valid":
        if needs_install:
            _assert_assertion_passed(artifacts, tool)
            assert result.is_successful(), f"valid {tool} pins must run: {result}"
            assert result.changed_count == 1, "exactly one installation change"
            if case.is_check_mode:
                _assert_plan_reported(artifacts, tool, marker)
            else:
                _assert_installer_ran(artifacts, tool, marker)
        else:
            _assert_skipped_state(artifacts, tool, marker)
            assert result.is_successful(), f"matching {tool}: {result}"
            assert result.changed_count == 0, "a matching version is unchanged"
    elif needs_install:
        assert not result.is_successful(), f"invalid {tool} pins must fail: {result}"
        assert result.failed_count == 1, "only the pin assertion may fail"
        _assert_failed_validation(artifacts, tool, architecture)
        assert not marker.exists(), "validation must fail before any install"
    else:
        _assert_skipped_state(artifacts, tool, marker)
        assert result.is_successful(), f"matching {tool} needs no validation: {result}"
        assert result.changed_count == 0, "a matching version is unchanged"

    _assert_untouched(executable, before)
