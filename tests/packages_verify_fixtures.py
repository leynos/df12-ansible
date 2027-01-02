"""Provide a real-Ansible fixture for the packages verification assertions.

The fixture builds a throwaway collection whose role imports the production
``requested_rpm_assertions.yml`` by absolute path, so the behaviour under test
is the shipped task file rather than a copy. A continuation sentinel task
follows the import, which distinguishes "the assertions passed" from "the
assertions never ran".

Two kinds of observation reach those assertions:

* an injected ``packages_requested_dnf_tool_facts`` variable, which reproduces
  the shape a real ``ansible.builtin.package_facts`` registration has; and
* a genuine skip or failure of the real module, preceded by a fixture module
  that seeds ``ansible_facts.packages`` with a stale copy. The seed exists to
  prove the assertions cannot fall back on an already-populated fact cache.
"""

from __future__ import annotations

import dataclasses
import pathlib
import typing as typ

import pytest
from packages_verify_helpers import (
    OBSERVATION_RESULT,
    OMIT,
    TOOLS,
    Observation,
    Omit,
    RunnerEvent,
    event_task_name,
    event_text,
)
from role_harness import RoleHarness, RoleHarnessConfig, RoleResult
from role_harness.runner_streams import run_playbook

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSERTIONS = REPO_ROOT / (
    "ansible/ansible_collections/df12/workstation/roles/packages"
    "/molecule/rocky10/requested_rpm_assertions.yml"
)

CONTINUATION_TASK = "Record successful verification continuation"


@dataclasses.dataclass(slots=True)
class PackagesVerificationCase:
    """Run the production assertions against one controlled observation."""

    harness: RoleHarness
    events: list[RunnerEvent]
    role_tasks: pathlib.Path
    sentinel: pathlib.Path

    def run(
        self,
        observation: Observation = OMIT,
        *,
        preamble: str = "",
        check: bool = False,
    ) -> RoleResult:
        """Run the assertions and return the real Ansible result.

        Parameters
        ----------
        observation : Observation
            Value for the registered query result, or ``OMIT`` to leave it
            undefined.
        preamble : str
            Fixture YAML to run before the import, used to stage a genuine
            skip or failure behind an already-populated fact cache.
        check : bool
            Run the role in Ansible check mode.

        Returns
        -------
        RoleResult
            Domain result for the whole role, including the sentinel task.
        """
        variables: dict[str, object] = {"packages_requested_dnf_tools": list(TOOLS)}
        if not isinstance(observation, Omit):
            variables[OBSERVATION_RESULT] = observation
        self.events.clear()
        self.sentinel.unlink(missing_ok=True)
        self.role_tasks.joinpath("main.yml").write_text(
            _role_tasks(preamble, self.sentinel), encoding="utf-8"
        )
        run = self.harness.check if check else self.harness.converge
        return run(variables)

    @property
    def continued(self) -> bool:
        """Whether the run reached the continuation sentinel."""
        return self.sentinel.exists()

    @property
    def started_tasks(self) -> list[str]:
        """Task names in the order Ansible started them."""
        return [
            event_task_name(event)
            for event in self.events
            if event.get("event") == "playbook_on_task_start"
        ]

    def failures(self, task_name: str | None = None) -> list[RunnerEvent]:
        """Return failure events, optionally limited to one task.

        Returns
        -------
        list[RunnerEvent]
            Failure events in their original order.
        """
        return [
            event
            for event in self.events
            if event.get("event") == "runner_on_failed"
            and (task_name is None or event_task_name(event) == task_name)
        ]

    def messages(self, event_name: str, task_name: str) -> list[str]:
        """Return the messages of matching events, in order.

        Returns
        -------
        list[str]
            One readable message per matching event.
        """
        return [
            event_text(event)
            for event in self.events
            if event.get("event") == event_name and event_task_name(event) == task_name
        ]

    def message_for(self, task_name: str) -> str:
        """Return the joined failure messages reported for *task_name*.

        Returns
        -------
        str
            The failure text, or an empty string when the task did not fail.
        """
        return "\n".join(event_text(event) for event in self.failures(task_name))


@pytest.fixture
def packages_verification(tmp_path: pathlib.Path) -> PackagesVerificationCase:
    """Create an isolated collection importing the production assertions.

    Returns
    -------
    PackagesVerificationCase
        The real-Ansible harness, its captured events, and the paths it owns.
    """
    collection_root = tmp_path / "collections"
    role_tasks = _create_test_collection(collection_root)
    events: list[RunnerEvent] = []

    def runner_run(**arguments: object) -> object:
        """Capture ordered events while preserving the real runner result.

        Returns
        -------
        object
            The real Ansible Runner result.
        """

        def record_event(event: RunnerEvent) -> bool:
            """Capture one Ansible task event.

            Returns
            -------
            bool
                Whether Ansible Runner should continue handling events.
            """
            events.append(event)
            return True

        arguments["event_handler"] = record_event
        return run_playbook(**arguments)

    harness = RoleHarness(
        tmp_path / "runner",
        "df12.packagesfix.verify",
        config=RoleHarnessConfig(
            repo_root=collection_root,
            collections_path=collection_root,
            runner_run=typ.cast("typ.Any", runner_run),
        ),
    )
    return PackagesVerificationCase(
        harness=harness,
        events=events,
        role_tasks=role_tasks,
        sentinel=tmp_path / "continued",
    )


SEED_MODULE = '''"""Publish test package facts without observing the host."""

from __future__ import annotations

from ansible.module_utils.basic import AnsibleModule


def main() -> None:
    """Publish the supplied package records as host package facts."""
    module = AnsibleModule(
        argument_spec={"packages": {"type": "dict", "required": True}},
        supports_check_mode=True,
    )
    module.exit_json(
        changed=False, ansible_facts={"packages": module.params["packages"]}
    )


if __name__ == "__main__":
    main()
'''


def _create_test_collection(collection_root: pathlib.Path) -> pathlib.Path:
    """Create the fixture collection and return its role's task directory.

    Returns
    -------
    pathlib.Path
        The task directory the fixture rewrites for each run.
    """
    collection = collection_root / "ansible_collections/df12/packagesfix"
    role_tasks = collection / "roles/verify/tasks"
    modules = collection / "plugins/modules"
    role_tasks.mkdir(parents=True)
    modules.mkdir(parents=True)
    (collection / "galaxy.yml").write_text(
        "namespace: df12\nname: packagesfix\nversion: 1.0.0\n",
        encoding="utf-8",
    )
    (modules / "seed_package_facts.py").write_text(SEED_MODULE, encoding="utf-8")
    return role_tasks


def _role_tasks(preamble: str, sentinel: pathlib.Path) -> str:
    """Return the fixture role that imports the production assertions.

    Returns
    -------
    str
        The role's task list, including the continuation sentinel.
    """
    return (
        "---\n"
        f"{preamble}"
        "- name: Verify the requested DNF tools\n"
        f'  ansible.builtin.import_tasks: "{ASSERTIONS}"\n'
        f"- name: {CONTINUATION_TASK}\n"
        "  ansible.builtin.command:\n"
        f'    argv: [/usr/bin/touch, "{sentinel}"]\n'
        "  changed_when: false\n"
        "  check_mode: false\n"
    )
