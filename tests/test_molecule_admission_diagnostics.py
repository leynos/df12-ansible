"""Preserve the actual admission fixture actions around failure-only diagnostics."""

from __future__ import annotations

import copy
import typing as typ

import yaml
from test_molecule_admission_diagnostics_fixtures import SCENARIO, admission_boundary

if typ.TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion


def test_lingering_action_keeps_its_original_guard_and_no_retry() -> None:
    """Evidence collection must not alter or retry the original loginctl prerequisite."""
    boundary = admission_boundary("linger")
    children = typ.cast("list[dict[str, object]]", boundary["block"])
    assert len(children) == 1, (
        "Only the original lingering action belongs in this boundary"
    )
    original = children[0]
    command = typ.cast("dict[str, object]", original["ansible.builtin.command"])
    assert command["argv"] == ["loginctl", "enable-linger", "builder"], (
        "Preserve the original lingering request"
    )
    assert command["creates"] == "/var/lib/systemd/linger/builder", (
        "Preserve the original idempotence guard"
    )
    assert "until" not in original and "retries" not in original, (
        "Diagnostics must not retry the failed action"
    )
    rescue = typ.cast("list[dict[str, object]]", boundary["rescue"])
    assert (
        rescue[0]["ansible.builtin.include_tasks"] == "tasks/failure_diagnostics.yml"
    ), "Use only the fixture-local diagnostic helper"


def test_full_cached_verification_region_keeps_order_and_body(
    snapshot: SnapshotAssertion,
) -> None:
    """The controlled local isolation must not remove real descriptor-verification stages."""
    boundary = admission_boundary("cached-launch")
    children = typ.cast("list[dict[str, object]]", boundary["block"])
    assert len(children) == 8, "Preserve every original cached-verification task"
    original = children[0]
    command = typ.cast("dict[str, object]", original["ansible.builtin.command"])
    argv = typ.cast("list[str]", command["argv"])
    assert argv[2] == 'ulimit -Sn 1024; exec "$@"', (
        "Keep the controlled caller's soft descriptor limit"
    )
    assert argv[-1] == "cat /proc/self/cgroup; exit 3", (
        "Keep the original cached compiler result contract"
    )
    assert original["failed_when"] == "admission_verify_cached.rc != 3", (
        "Return code three remains required"
    )
    assert original["changed_when"] is False, (
        "Cached verification must remain unchanged"
    )
    environment = typ.cast("dict[str, str]", original["environment"])
    assert (
        environment["XDG_RUNTIME_DIR"] == "/run/user/{{ admission_verify_uid.stdout }}"
    ), "Keep the builder's user-manager context"
    assertion = typ.cast("dict[str, object]", children[-1]["ansible.builtin.assert"])
    assert assertion["that"] == [
        "admission_verify_cached.stdout is search('/buildlimits-sccache[.]service$', multiline=True)"
    ], "Keep the exact managed-server placement predicate"
    supervisor_unit = typ.cast("dict[str, str]", children[1]["ansible.builtin.slurp"])
    assert (
        supervisor_unit["src"]
        == "{{ ansible_env.HOME }}/.config/systemd/user/buildlimits-supervisor.service"
    ), "Read the original rendered supervisor unit from the managed owner's home"
    normalized = copy.deepcopy(children)
    normalized_command = typ.cast(
        "dict[str, object]", normalized[0]["ansible.builtin.command"]
    )
    normalized_argv = typ.cast("list[str]", normalized_command["argv"])
    normalized_argv[-1] = "<cached-compiler-cgroup-query>"
    normalized_unit = typ.cast("dict[str, str]", normalized[1]["ansible.builtin.slurp"])
    normalized_unit["src"] = "<owner-supervisor-unit>"
    assert normalized == snapshot, (
        "Pin complete task bodies and relative order, including descriptor checks"
    )
    play = yaml.safe_load((SCENARIO / "verify.yml").read_text(encoding="utf-8"))[0]
    assert play["become_user"] == "builder", (
        "The real controlled caller must retain builder identity"
    )
    index = next(
        index
        for index, task in enumerate(play["tasks"])
        if task["name"] == boundary["name"]
    )
    assert play["tasks"][index + 1]["name"] == "Stop the managed sccache server", (
        "Later verification stages must follow the original contiguous boundary"
    )


def test_diagnostics_are_bounded_read_only_and_export_before_original_failure() -> None:
    """Private controller evidence must survive diagnostics without changing services."""
    tasks = yaml.safe_load(
        (SCENARIO / "tasks/failure_diagnostics.yml").read_text(encoding="utf-8")
    )
    remember, capture = tasks[:2]
    saved = remember["ansible.builtin.set_fact"]
    assert (
        saved["admission_fixture_original_result"] == "{{ ansible_failed_result }}"
    ), "Save the full original result before diagnostics"
    assert (
        saved["admission_fixture_original_task"] == "{{ ansible_failed_task.name }}"
    ), "Save the actual failed task first"
    argv = capture["ansible.builtin.command"]["argv"]
    assert "/usr/bin/timeout" in argv and "--kill-after=" in argv, (
        "Every diagnostic requires a deadline and kill grace"
    )
    assert "head -c" in argv, "Bound bytes during capture rather than after execution"
    assert capture["failed_when"] is False and capture["changed_when"] is False, (
        "Failed read-only diagnostics cannot become the action failure"
    )
    for item in capture["loop"]:
        assert item["owner"] in {"root", "builder"}, (
            "Separate system diagnostics from owner diagnostics"
        )
        assert not {"start", "stop", "restart", "unmask", "enable"}.intersection(
            item["argv"]
        ), "No diagnostic may mutate a service"
    assert all("ignore_errors" not in task for task in tasks), (
        "Use bounded explicit diagnostic outcomes rather than ignored errors"
    )


def test_controller_export_retains_native_version_and_original_error() -> None:
    """Export outcomes must be reported privately before the saved failure is raised."""
    tasks = yaml.safe_load(
        (SCENARIO / "tasks/failure_diagnostics.yml").read_text(encoding="utf-8")
    )
    assemble, export_boundary, report, failure = tasks[2:]
    identity_guard, directory, export = export_boundary["block"]
    assert (
        identity_guard["name"] == "Require a diagnostic instance identity before export"
    ), "Validate the identity before either controller filesystem operation"
    identity_assertion = identity_guard["ansible.builtin.assert"]
    assert identity_assertion["that"] == [
        "admission_fixture_diagnostic_instance | length > 0"
    ], "Require a nonempty resolved identity without inventing a fallback"
    assert "admission_fixture_diagnostic_suffix" in identity_assertion["fail_msg"], (
        "Explain the explicit diagnostic identity option"
    )
    assert "MOLECULE_INSTANCE_SUFFIX" in identity_assertion["fail_msg"], (
        "Explain the environment identity option when no override is supplied"
    )
    record = assemble["ansible.builtin.set_fact"]["admission_fixture_diagnostic_record"]
    assert record["ansible_version"] == "{{ ansible_version.full }}", (
        "Record the actual executing native version"
    )
    path = assemble["ansible.builtin.set_fact"]["admission_fixture_diagnostic_path"]
    assert "diagnostic_instance" in path and "diagnostic_stage" in path, (
        "Isolate evidence by run instance and failure boundary"
    )
    assert directory["ansible.builtin.file"]["mode"] == "0700", (
        "Keep controller evidence directories private"
    )
    assert export["ansible.builtin.copy"]["mode"] == "0600", (
        "Keep controller evidence files private"
    )
    for task in (directory, export):
        assert task["delegate_to"] == "localhost" and task["become"] is False, (
            "Controller export must never become root"
        )
    assert directory["failed_when"] is False, (
        "Directory diagnostics must tolerate failure before the export attempt"
    )
    assert "failed_when" not in export, (
        "Native copy failures must enter rescue and retain secondary evidence"
    )
    secondary = export_boundary["rescue"][0]["ansible.builtin.set_fact"]
    assert "admission_fixture_original_result" not in secondary, (
        "A secondary export exception must never overwrite the saved action result"
    )
    assert (
        secondary["admission_fixture_diagnostic_export_failure"]["result"]
        == "{{ ansible_failed_result }}"
    ), "Retain native action-plugin failures independently of the original error"
    assert all(
        "default({})" in value
        for key, value in report["ansible.builtin.debug"]["msg"].items()
        if key != "path"
    ), "Missing export registers must not interrupt original-error reporting"
    assert "export" in report["ansible.builtin.debug"]["msg"], (
        "Report export outcomes before re-raising"
    )
    assert (
        "admission_fixture_original_result" in failure["ansible.builtin.fail"]["msg"]
    ), "Always finish with the saved original error"
