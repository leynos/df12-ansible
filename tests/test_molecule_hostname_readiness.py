"""Pin the system fixture's hostname-bus prerequisite and failure boundary."""

from pathlib import Path

import yaml
from ansible_test_utils import flatten_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_system_converge_proves_hostname_service_before_real_role() -> None:
    """The production role must wait for service queries rather than socket presence."""
    path = (
        REPO_ROOT
        / "ansible/ansible_collections/df12/workstation/roles/system/molecule/rocky10/converge.yml"
    )
    play = yaml.safe_load(path.read_text(encoding="utf-8"))[0]
    tasks = flatten_tasks(play.get("tasks", []))
    includes = [
        task["ansible.builtin.include_role"]
        for task in tasks
        if "ansible.builtin.include_role" in task
    ]
    assert includes, "The system converge must compose readiness and the real role"
    assert includes[0].get("tasks_from") == "hostname_service_readiness", (
        "Hostname service readiness must precede the production role"
    )


def test_real_role_and_rescue_follow_the_hostname_prerequisite() -> None:
    """Readiness failures and later role failures share the same diagnostic boundary."""
    play = yaml.safe_load(
        (
            REPO_ROOT
            / "ansible/ansible_collections/df12/workstation/roles/system/molecule/rocky10/converge.yml"
        ).read_text(encoding="utf-8")
    )[0]
    boundary = play["tasks"][0]
    assert len(boundary["block"]) == 2, "Exactly readiness then the real role must run"
    real_role = boundary["block"][1]["ansible.builtin.include_role"]
    assert "MOLECULE_PROJECT_DIRECTORY" in real_role["name"], (
        "The fixture must retain the actual production role"
    )
    rescue = boundary["rescue"][0]["ansible.builtin.include_role"]
    assert rescue["tasks_from"] == "system_bus_diagnostics", (
        "Both failure paths must diagnose before cleanup"
    )


def test_queries_and_diagnostics_are_read_only_and_bounded() -> None:
    """Readiness uses both real service queries; every diagnostic has a kill grace."""
    role = (
        REPO_ROOT
        / "ansible/ansible_collections/df12/agent_configs/roles/molecule_support"
    )
    readiness = yaml.safe_load(
        (role / "tasks/hostname_service_readiness.yml").read_text(encoding="utf-8")
    )
    probe = readiness[0]
    assert probe["loop"] == ["--transient", "--static"], (
        "Both hostname service paths must be exercised"
    )
    assert probe["ansible.builtin.command"]["argv"][0] == "/usr/bin/timeout", (
        "GNU timeout must bound each query"
    )
    assert probe["ansible.builtin.command"]["argv"][-1] == "status", (
        "Probes must remain read-only status queries"
    )
    assert probe["changed_when"] is False, (
        "Readiness must not invalidate Molecule idempotence"
    )
    diagnostics = yaml.safe_load(
        (role / "tasks/system_bus_diagnostics.yml").read_text(encoding="utf-8")
    )
    capture, collect, report, failure = diagnostics
    assert (
        "ansible_failed_result"
        in capture["ansible.builtin.set_fact"][
            "molecule_support_system_bus_original_result"
        ]
    ), "Capture the original result before diagnostics"
    argv = collect["ansible.builtin.command"]["argv"]
    assert "/usr/bin/timeout" in argv and "--kill-after=" in argv, (
        "Every diagnostic must have a timeout and kill grace"
    )
    assert "head -c" in argv, "Output must be bounded before Ansible captures it"
    assert collect["failed_when"] is False, "Diagnostic failures must be tolerated"
    assert (
        "ansible_version.full"
        in report["ansible.builtin.debug"]["msg"]["ansible_version"]
    ), "Record the actual executing Ansible version"
    assert (
        "molecule_support_system_bus_original_result"
        in failure["ansible.builtin.fail"]["msg"]
    ), "The final error must retain the original result"
