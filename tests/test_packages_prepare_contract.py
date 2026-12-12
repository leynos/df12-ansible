"""Contracts for the packages Molecule scenario's prepare play.

The verify play and the RPM assertion file are covered by
``test_packages_scenario_contract.py``. This module owns the other play: how
the scenario makes the RPM Python binding available to the interpreter that
``ansible.builtin.package_facts`` uses, and the interpreter pin that binding
must match.
"""

from __future__ import annotations

import re
from pathlib import Path

from test_yaml_task_utils import (
    YamlTask,
    leaf_strings,
    load_yaml_tasks,
    play_tasks,
    task_module,
)
from yaml_task_modules import iter_task_modules

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGES_SCENARIO = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/packages/molecule/rocky10"
)
PACKAGES_PREPARE = PACKAGES_SCENARIO / "prepare.yml"
PACKAGES_MOLECULE = PACKAGES_SCENARIO / "molecule.yml"


def task_text(task: YamlTask) -> str:
    """Return every string in *task* as one searchable document."""
    return "\n".join(leaf_strings(task))


def prepare_interpreter() -> object:
    """Return the interpreter the prepare play probes.

    ``ansible_python_interpreter`` is a connection-plugin option rather than a
    play variable, so the play cannot read it and names the pinned path itself.

    Returns
    -------
    object
        The value of the play's ``packages_verification_interpreter`` variable.
    """
    play = load_yaml_tasks(PACKAGES_PREPARE)[0]
    variables = play.get("vars")
    assert isinstance(variables, dict), "prepare must name the interpreter it probes"
    return variables.get("packages_verification_interpreter")


class TestPackagesPreparePlay:
    """Exercise the scenario's RPM Python binding prerequisite."""

    def test_prepare_declares_python3_rpm_once(self) -> None:
        """The binding is a declared, deterministic fixture prerequisite."""
        installs = [
            task
            for module, task in iter_task_modules(play_tasks(PACKAGES_PREPARE))
            if module == "ansible.builtin.dnf"
        ]

        assert len(installs) == 1, (
            "prepare must install its prerequisites in one DNF transaction, got "
            f"{len(installs)}"
        )
        names = task_module(installs[0], "ansible.builtin.dnf").get("name")
        assert isinstance(names, list), "the DNF install must name its packages"
        assert names.count("python3-rpm") == 1, (
            f"prepare must declare python3-rpm exactly once, got {names!r}"
        )
        assert "sudo" in names, "prepare must keep the sudo prerequisite"

    def test_prepare_probes_the_scenario_interpreter_binding(self) -> None:
        """A successful DNF install alone does not prove the binding imports."""
        probes = [
            task
            for module, task in iter_task_modules(play_tasks(PACKAGES_PREPARE))
            if module == "ansible.builtin.command"
        ]

        assert len(probes) == 1, "prepare must probe the binding with one command"
        probe = probes[0]
        argv = task_module(probe, "ansible.builtin.command").get("argv")
        assert argv == [
            "{{ packages_verification_interpreter }}",
            "-c",
            "import rpm",
        ], f"the probe must import rpm in the scenario's own interpreter, got {argv!r}"
        assert probe.get("changed_when") is False, "the probe must not report change"
        assert probe.get("ignore_errors") is True, (
            "the probe must stay observable so its assertion can report stderr"
        )
        assert probe.get("register") == "packages_rpm_binding_probe", (
            "the probe result must be registered for the assertion"
        )

    def test_prepare_asserts_the_probe_with_its_interpreter_and_stderr(self) -> None:
        """A failed import fails the scenario with an actionable diagnostic."""
        assertions = [
            task
            for module, task in iter_task_modules(play_tasks(PACKAGES_PREPARE))
            if module == "ansible.builtin.assert"
        ]
        binding_assertions = [
            task
            for task in assertions
            if "packages_rpm_binding_probe" in task_text(task)
        ]

        assert len(binding_assertions) == 1, (
            "prepare must assert the recorded binding probe result"
        )
        cells = task_module(binding_assertions[0], "ansible.builtin.assert")
        # Pinned as the whole predicate rather than by substring: an inverted
        # condition such as `rc != 0` would satisfy any check that only looks
        # for the reference, and would pass a scenario whose binding is broken.
        assert cells["that"] == [
            "packages_rpm_binding_probe.rc | default(1) | int == 0"
        ], (
            "the assertion must require a zero return code, so a failed import "
            f"fails the scenario, got {cells['that']!r}"
        )
        diagnostic = str(cells.get("fail_msg"))
        assert "packages_verification_interpreter" in diagnostic, (
            "the diagnostic must name the interpreter that failed"
        )
        assert "packages_rpm_binding_probe.stderr" in diagnostic, (
            "the diagnostic must carry the interpreter's stderr"
        )

    def test_scenario_pins_the_verification_interpreter(self) -> None:
        """Molecule runs the scenario with the interpreter the probe checks."""
        configuration = PACKAGES_MOLECULE.read_text(encoding="utf-8")
        pinned = re.search(r"interpreter_python:\s*(\S+)", configuration)

        assert pinned is not None, (
            "the scenario must pin the interpreter probed by the fixture"
        )
        probed = prepare_interpreter()
        assert probed == pinned.group(1), (
            "the probe must use the interpreter molecule.yml runs modules with, "
            f"got {probed!r} against {pinned.group(1)!r}"
        )
