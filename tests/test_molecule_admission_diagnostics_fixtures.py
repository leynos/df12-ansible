"""Build controlled admission fixtures around the existing repository role runner."""

from __future__ import annotations

import copy
import dataclasses
import functools
import json
import os
import sys
import typing as typ
from pathlib import Path

import yaml
from role_harness import RoleHarness, RoleHarnessConfig
from role_harness.runner_streams import run_playbook

REPO_ROOT = Path(__file__).resolve().parents[1]
SCENARIO = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/buildlimits/roles/admission/molecule/rocky10"
)
_NAMES = {
    "linger": "Give the owner a lingering user manager",
    "cached-launch": "Compile through the adapter with the cache",
}
_COMMAND = '''"""Simulate only this test's controlled admission commands."""
import json
import os
import sys
import time
from pathlib import Path
name = Path(sys.argv[0]).name
with Path(os.environ["ADMISSION_TEST_TRACE"]).open("a", encoding="utf-8") as stream:
    stream.write(json.dumps({"command": name, "arguments": sys.argv[1:]}) + "\\n")
outcome = os.environ["ADMISSION_TEST_OUTCOME"]
if name == "loginctl":
    if outcome == "fail":
        print("controlled-linger-failure", file=sys.stderr)
        sys.exit(1)
    Path(os.environ["ADMISSION_TEST_LINGER_MARKER"]).touch()
elif name == "build-limits-rustc":
    if outcome == "fail":
        print("build-limits: the supervisor refused: launch-failed", file=sys.stderr)
        sys.exit(1)
    unit = "outside.scope" if outcome == "wrong-cgroup" else "buildlimits-sccache.service"
    print("0::/fixture/" + unit)
    sys.exit(3)
else:
    print("diagnostic " + name + "x" * 1000, flush=True)
    mode = os.environ["ADMISSION_TEST_DIAGNOSTICS"]
    if mode == "hung":
        time.sleep(3)
    if mode == "failed":
        sys.exit(7)
'''


def admission_boundary(stage: str) -> dict[str, object]:
    """Load the actual scenario boundary containing the selected original action.

    Parameters
    ----------
    stage
        Lingering prerequisite or cached verification boundary.

    Returns
    -------
    dict[str, object]
        Independent copy preserving original scenario actions and rescue wiring.
    """
    filename = "prepare.yml" if stage == "linger" else "verify.yml"
    play = yaml.safe_load((SCENARIO / filename).read_text(encoding="utf-8"))[0]
    for task in play["tasks"]:
        if task["name"] == _NAMES[stage]:
            return typ.cast("dict[str, object]", copy.deepcopy(task))
        if any(child.get("name") == _NAMES[stage] for child in task.get("block", [])):
            return typ.cast("dict[str, object]", copy.deepcopy(task))
    message = "The actual admission fixture must retain its original action"
    raise AssertionError(message)


@dataclasses.dataclass(slots=True)
class AdmissionDiagnosticCase:
    """Observe native Ansible results and exclusively controlled local commands.

    Attributes
    ----------
    harness
        Existing repository role runner.
    artifact
        Expected controller JSON evidence path.
    variables
        Local fixture paths and command-control variables.
    events
        Native events retained without changing the runner's artifact handling.
    trace
        Ordered controlled command record.
    """

    harness: RoleHarness
    artifact: Path
    variables: dict[str, object]
    events: list[dict[str, object]]
    trace: Path

    def failures(self) -> list[str]:
        """Read native failure messages from the supported event observer.

        Returns
        -------
        list[str]
            Ordered original and final task failure messages.
        """
        messages = []
        for event in self.events:
            if event.get("event") == "runner_on_failed":
                data = typ.cast("dict[str, object]", event["event_data"])
                result = typ.cast("dict[str, object]", data["res"])
                messages.append(str(result.get("msg", "")))
        return messages

    def commands(self) -> list[str]:
        """Read executable names from the controlled local command record.

        Returns
        -------
        list[str]
            Names in their actual execution order.
        """
        return [
            json.loads(line)["command"]
            for line in self.trace.read_text(encoding="utf-8").splitlines()
        ]


def _observe(events: list[dict[str, object]], event: dict[str, object]) -> bool:
    """Retain event evidence while leaving normal runner artifacts enabled.

    Returns
    -------
    bool
        True, preserving the existing harness's event parser inputs.
    """
    events.append(event)
    return True


def _commands(tmp_path: Path) -> tuple[Path, Path]:
    """Install only temporary admission and read-only diagnostic command doubles.

    Returns
    -------
    tuple[pathlib.Path, pathlib.Path]
        Fake PATH directory and owner home containing controlled entry points.
    """
    binary = tmp_path / "bin"
    binary.mkdir()
    script = binary / "controlled-command"
    script.write_text(f"#!{sys.executable}\n{_COMMAND}", encoding="utf-8")
    script.chmod(0o755)
    for name in (
        "loginctl",
        "ps",
        "systemctl",
        "stat",
        "journalctl",
        "cat",
        "readlink",
        "rpm",
    ):
        (binary / name).symlink_to(script)
    home = tmp_path / "owner"
    owner_bin = home / ".local/bin"
    owner_bin.mkdir(parents=True)
    for name in ("build-limits-status", "build-limits-rustc"):
        (owner_bin / name).symlink_to(script)
    return binary, home


def _fixture_role(tmp_path: Path, stage: str, diagnostics: str) -> Path:
    """Relocate the actual boundary; isolate cached command/assert from host checks.

    Returns
    -------
    pathlib.Path
        Collection root containing actual helper bytes and a controlled wrapper.

    Notes
    -----
    Local cached behavior isolates the original command and final cached-cgroup
    assertion. Structural contracts pin all intervening real fixture stages;
    full Molecule executes those unchanged stages on the disposable container.
    """
    collections = tmp_path / "ansible_collections"
    tasks = collections / "fixture/admission/roles/diagnostics/tasks"
    tasks.mkdir(parents=True)
    boundary = admission_boundary(stage)
    children = typ.cast("list[dict[str, object]]", boundary.get("block", [boundary]))
    if stage == "linger":
        command = typ.cast("dict[str, object]", children[0]["ansible.builtin.command"])
        command["creates"] = str(tmp_path / "linger-marker")
    else:
        boundary["block"] = [children[0], children[-1]]
    rescue = typ.cast("list[dict[str, object]]", boundary["rescue"])
    rescue[0]["ansible.builtin.include_tasks"] = str(tasks / "failure_diagnostics.yml")
    rescue_vars = typ.cast("dict[str, object]", rescue[0]["vars"])
    rescue_vars["admission_fixture_diagnostic_home"] = str(tmp_path / "owner")
    boundary["environment"] = "{{ admission_test_environment }}"
    (tasks / "main.yml").write_text(yaml.safe_dump([boundary]), encoding="utf-8")
    helper = (SCENARIO / "tasks/failure_diagnostics.yml").read_text(encoding="utf-8")
    if diagnostics == "invalid-arguments":
        # Native module argument validation happens before command.py creates
        # its normal output fields. No diagnostic executable starts here.
        helper_tasks = yaml.safe_load(helper)
        helper_tasks[1]["ansible.builtin.command"]["argv"] = {"fixture": "invalid-type"}
        helper = yaml.safe_dump(helper_tasks)
    (tasks / "failure_diagnostics.yml").write_text(helper, encoding="utf-8")
    return collections


@dataclasses.dataclass(frozen=True, slots=True)
class AdmissionDiagnosticControls:
    """Select immutable outcomes for the controlled action and evidence boundaries.

    Attributes
    ----------
    outcome
        Action outcome: fail, healthy, or wrong-cgroup; defaults to fail.
    diagnostics
        Diagnostic behaviour: failed, hung, oversized, or invalid-arguments;
        defaults to failed.
    export_failure
        Block the controller export destination with a regular file when true;
        defaults to false.
    """

    outcome: str = "fail"
    diagnostics: str = "failed"
    export_failure: bool = False


_DEFAULT_CONTROLS = AdmissionDiagnosticControls()


def make_admission_case(
    tmp_path: Path,
    stage: str,
    *,
    controls: AdmissionDiagnosticControls = _DEFAULT_CONTROLS,
) -> AdmissionDiagnosticCase:
    """Build one native-role fixture with safe command and export failure controls.

    Parameters
    ----------
    tmp_path
        Isolated fixture, runner, and artifact root.
    stage
        Original lingering or cached-launch action to exercise.
    controls
        Immutable action, diagnostic, and controller-export outcome selection.

    Returns
    -------
    AdmissionDiagnosticCase
        Native runner and observations for the actual selected failure boundary.
    """
    collections = _fixture_role(tmp_path, stage, controls.diagnostics)
    binary, home = _commands(tmp_path)
    trace = tmp_path / "commands.jsonl"
    directory = tmp_path / "artifacts"
    if controls.export_failure:
        directory.write_text("blocked", encoding="utf-8")
    variables = {
        "ansible_become": False,
        "ansible_env": {"HOME": str(home)},
        "admission_fixture_uid": {"stdout": str(os.getuid())},
        "admission_verify_uid": {"stdout": str(os.getuid())},
        "admission_verify_bin": str(home / ".local/bin"),
        "admission_fixture_diagnostic_directory": str(directory),
        "admission_fixture_diagnostic_suffix": "controlled",
        "admission_fixture_diagnostic_home": str(home),
        "admission_fixture_diagnostic_timeout": 1,
        "admission_fixture_diagnostic_kill_after": 0.1,
        "admission_fixture_diagnostic_bytes": 64,
        "admission_test_environment": {
            "PATH": str(binary) + ":/usr/bin:/bin",
            "ADMISSION_TEST_TRACE": str(trace),
            "ADMISSION_TEST_OUTCOME": controls.outcome,
            "ADMISSION_TEST_DIAGNOSTICS": controls.diagnostics,
            "ADMISSION_TEST_LINGER_MARKER": str(tmp_path / "linger-marker"),
        },
    }
    events: list[dict[str, object]] = []
    observer = functools.partial(
        run_playbook, event_handler=functools.partial(_observe, events)
    )
    config = RoleHarnessConfig(
        collections_path=collections, repo_root=tmp_path, runner_run=observer
    )
    harness = RoleHarness(
        tmp_path / "execution", "fixture.admission.diagnostics", config=config
    )
    return AdmissionDiagnosticCase(
        harness, directory / f"controlled-{stage}.json", variables, events, trace
    )
