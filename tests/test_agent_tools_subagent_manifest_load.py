"""Behavioural tests for the agent_tools subagent manifest load tasks.

The static wiring assertions in ``test_agent_tools_subagents`` pin the
task shapes; these tests execute
``ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/subagent_manifest.yml`` through
ansible-runner against localhost to prove the manifest is read from the
managed host's agent-helper-scripts checkout (the remote-aware ``slurp``
path) and that a missing checkout fails loudly with the diagnostic
message rather than skipping silently.
"""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

import pytest
import yaml
from ansible_runner import interface
from conftest import (
    AGENT_TOOLS_SUBAGENT_MANIFEST_TASKS,
    AGENT_TOOLS_TASKS,
    REPO_ROOT,
)
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks

if typ.TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion

MANIFEST_FIXTURE: dict[str, object] = {
    "agent_tools_subagents": [
        {
            "name": "wyvern",
            "description": "Fast reconnaissance sub-agent.",
            "instructions": "You are wyvern.\n",
            "providers": {"claude": {"enabled": True}},
        },
        {
            "name": "scribe",
            "description": "Documentation sub-agent.",
            "instructions": "You are scribe.\n",
            "providers": {"codex": {"enabled": True}},
        },
    ],
}


def _run_manifest_load(
    tmp_path: Path, helper_checkout: Path
) -> tuple[int, tuple[dict[str, object], ...]]:
    """Run the manifest-load task file against *helper_checkout* on localhost."""
    # Returns the ansible-runner return code and the raw runner events so
    # callers can assert on both the outcome and the failure diagnostics.
    private_data_dir = tmp_path / "runner"
    project_dir = private_data_dir / "project"
    project_dir.mkdir(parents=True)
    loaded_json = tmp_path / "loaded.json"
    playbook: list[dict[str, object]] = [
        {
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars": {
                "agent_tools_repos": {"agent_helper": str(helper_checkout)},
            },
            "tasks": [
                {
                    "name": "Load agent_tools subagent manifest",
                    "ansible.builtin.include_tasks": str(
                        AGENT_TOOLS_SUBAGENT_MANIFEST_TASKS
                    ),
                },
                {
                    "name": "Persist the loaded manifest for the test",
                    "ansible.builtin.copy": {
                        "dest": str(loaded_json),
                        "content": "{{ agent_tools_loaded_subagents | to_json }}",
                        "mode": "0600",
                    },
                },
            ],
        },
    ]
    (project_dir / "playbook.yml").write_text(
        yaml.safe_dump(playbook), encoding="utf-8"
    )
    runner = interface.run(
        private_data_dir=str(private_data_dir),
        playbook="playbook.yml",
        inventory="localhost ansible_connection=local",
        envvars={
            "ANSIBLE_HOME": str(tmp_path / ".ansible"),
            "ANSIBLE_LOCAL_TEMP": str(tmp_path / ".ansible-tmp"),
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_RETRY_FILES_ENABLED": "0",
        },
        quiet=True,
    )
    events = tuple(
        typ.cast("dict[str, object]", event)
        for event in runner.events
        if isinstance(event, dict)
    )
    return runner.rc, events


def _failure_messages(events: tuple[dict[str, object], ...]) -> str:
    """Concatenate the ``msg`` fields of every failed-task runner event."""
    messages: list[str] = []
    for event in events:
        if event.get("event") != "runner_on_failed":
            continue
        event_data = typ.cast("dict[str, object]", event.get("event_data", {}))
        result = typ.cast("dict[str, object]", event_data.get("res", {}))
        messages.append(str(result.get("msg", "")))
    return " ".join(" ".join(messages).split())


def _factory_droid_snapshot(home_dir: Path) -> dict[str, dict[str, object]]:
    """Return rendered droids keyed by stable paths relative to the test home."""
    droids_directory = home_dir / ".factory/droids"
    rendered: dict[str, dict[str, object]] = {}
    for path in sorted(droids_directory.glob("*.md")):
        content = path.read_text(encoding="utf-8")
        rendered[path.relative_to(home_dir).as_posix()] = {
            "lines": content.splitlines(),
            "ends_with_newline": content.endswith("\n"),
        }
    return rendered


def _run_factory_droid_provisioning(
    tmp_path: Path,
    helper_checkout: Path,
    *,
    factory_runtime_enabled: bool,
) -> tuple[int, tuple[dict[str, object], ...], Path]:
    """Run the role's manifest and Factory Droid tasks through Ansible Runner."""
    private_data_dir = tmp_path / "factory-runner"
    project_dir = private_data_dir / "project"
    project_dir.mkdir(parents=True)
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    configure_task = find_yaml_task(
        load_yaml_tasks(AGENT_TOOLS_TASKS), "Configure Factory Droid subagents"
    )
    playbook: list[dict[str, object]] = [
        {
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars": {
                "agent_tools_repos": {"agent_helper": str(helper_checkout)},
                "agent_tools_run_runtime_config": True,
                "agent_tools_factory_droid_requested": True,
                "agent_tools_configure_factory_droid_runtime": (
                    factory_runtime_enabled
                ),
            },
            "tasks": [
                {
                    "name": "Load agent_tools subagent manifest",
                    "ansible.builtin.include_tasks": str(
                        AGENT_TOOLS_SUBAGENT_MANIFEST_TASKS
                    ),
                },
                configure_task,
            ],
        },
    ]
    (project_dir / "playbook.yml").write_text(
        yaml.safe_dump(playbook), encoding="utf-8"
    )
    runner = interface.run(
        private_data_dir=str(private_data_dir),
        playbook="playbook.yml",
        inventory="localhost ansible_connection=local",
        envvars={
            "HOME": str(home_dir),
            "ANSIBLE_COLLECTIONS_PATH": str(REPO_ROOT / "ansible/ansible_collections"),
            "ANSIBLE_HOME": str(tmp_path / ".ansible-factory"),
            "ANSIBLE_LOCAL_TEMP": str(tmp_path / ".ansible-factory-tmp"),
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_RETRY_FILES_ENABLED": "0",
        },
        quiet=True,
    )
    events = tuple(
        typ.cast("dict[str, object]", event)
        for event in runner.events
        if isinstance(event, dict)
    )
    return runner.rc, events, home_dir


def test_manifest_load_reads_the_staged_checkout(tmp_path: Path) -> None:
    """A staged checkout converges and yields the manifest's entry list."""
    helper_checkout = tmp_path / "agent-helper-scripts"
    (helper_checkout / "agents").mkdir(parents=True)
    (helper_checkout / "agents" / "subagents.yml").write_text(
        yaml.safe_dump(MANIFEST_FIXTURE), encoding="utf-8"
    )

    rc, events = _run_manifest_load(tmp_path, helper_checkout)

    assert rc == 0, f"manifest load must converge: {_failure_messages(events)}"
    loaded = json.loads((tmp_path / "loaded.json").read_text(encoding="utf-8"))
    entries = loaded["agent_tools_subagents"]
    assert [entry["name"] for entry in entries] == ["wyvern", "scribe"], (
        "the loaded fact must preserve the manifest's entry list so the "
        "downstream Codex, Claude, and goose loops see every subagent"
    )


def test_factory_droid_task_renders_manifest_entries(
    tmp_path: Path,
    snapshot: SnapshotAssertion,
) -> None:
    """Enabled Factory runtime renders every neutral manifest entry as a droid."""
    helper_checkout = tmp_path / "agent-helper-scripts"
    (helper_checkout / "agents").mkdir(parents=True)
    (helper_checkout / "agents" / "subagents.yml").write_text(
        yaml.safe_dump(MANIFEST_FIXTURE), encoding="utf-8"
    )

    rc, events, home_dir = _run_factory_droid_provisioning(
        tmp_path, helper_checkout, factory_runtime_enabled=True
    )

    assert rc == 0, (
        f"Factory Droid provisioning must converge: {_failure_messages(events)}"
    )
    rendered = _factory_droid_snapshot(home_dir)
    assert set(rendered) == {
        ".factory/droids/scribe.md",
        ".factory/droids/wyvern.md",
    }, "Factory provisioning must create only the manifest droid paths"
    assert rendered == snapshot, "Factory droid Markdown must match the snapshot"


def test_factory_droid_task_skips_when_runtime_gate_is_disabled(tmp_path: Path) -> None:
    """Disabled Factory runtime leaves the user droids directory untouched."""
    helper_checkout = tmp_path / "agent-helper-scripts"
    (helper_checkout / "agents").mkdir(parents=True)
    (helper_checkout / "agents" / "subagents.yml").write_text(
        yaml.safe_dump(MANIFEST_FIXTURE), encoding="utf-8"
    )

    rc, events, home_dir = _run_factory_droid_provisioning(
        tmp_path, helper_checkout, factory_runtime_enabled=False
    )

    assert rc == 0, (
        f"disabled Factory Droid provisioning must skip: {_failure_messages(events)}"
    )
    assert not (home_dir / ".factory/droids").exists(), (
        "the disabled Factory runtime gate must not create droid files"
    )


def test_manifest_load_fails_loudly_when_checkout_is_missing(
    tmp_path: Path,
) -> None:
    """A missing checkout fails with the diagnostic assert, not a skip."""
    missing_checkout = tmp_path / "absent-checkout"

    rc, events = _run_manifest_load(tmp_path, missing_checkout)

    assert rc != 0, "a missing checkout must fail the play, not skip silently"
    failures = _failure_messages(events)
    expected_fragments = (
        "Cannot load the subagent manifest",
        "agents/subagents.yml is missing",
        "agent_tools_clone_remote_repos",
    )
    missing_fragments = tuple(
        fragment for fragment in expected_fragments if fragment not in failures
    )
    assert not missing_fragments, (
        "missing manifest-checkout diagnostic fragments: "
        f"{missing_fragments!r}; failures were {failures!r}"
    )


@pytest.mark.parametrize(
    "manifest",
    [
        pytest.param(["wyvern", "scribe"], id="top_level_list"),
        pytest.param(
            {"agent_tools_subagents": "not-a-list"}, id="subagents_not_a_list"
        ),
        pytest.param({"subagents": []}, id="wrong_key_name"),
    ],
)
def test_manifest_load_fails_loudly_when_structure_is_malformed(
    tmp_path: Path, manifest: object
) -> None:
    """A wrongly shaped manifest trips the structure guard instead of skipping."""
    helper_checkout = tmp_path / "agent-helper-scripts"
    (helper_checkout / "agents").mkdir(parents=True)
    (helper_checkout / "agents" / "subagents.yml").write_text(
        yaml.safe_dump(manifest), encoding="utf-8"
    )

    rc, events = _run_manifest_load(tmp_path, helper_checkout)

    assert rc != 0, f"malformed manifest {manifest!r} must fail the play"
    failures = _failure_messages(events)
    assert "did not parse into the expected structure" in failures, (
        f"malformed manifest {manifest!r} must trip the structure guard"
    )
    assert "agent_tools_subagents" in failures, (
        "the diagnostic must name the expected agent_tools_subagents list"
    )
