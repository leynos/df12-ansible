"""Property tests for bash-completion RPM state transitions.

The role's installation decision and subsequent check-mode guards are Jinja
expressions in its task file.  These tests render those exact expressions
against generated RPM probe results, rather than duplicating their logic in
Python, so they cover the states an operator can encounter without drifting
from the Ansible implementation.
"""

from __future__ import annotations

import dataclasses

import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from jinja2 import Environment, Template
from test_bash_completion_role import (
    BASH_COMPLETION_TASKS,
    CHECK_MODE_REPORT_TASK,
    INSTALL_BLOCK,
    NEEDS_INSTALL_TASK,
    VERIFY_TASK,
)
from test_yaml_task_utils import YamlTask, find_yaml_task, load_yaml_tasks

PINNED_EVR = "1:2.18.0-1.el10"


@dataclasses.dataclass(frozen=True, slots=True)
class RpmProbe:
    """A generated RPM query result and the role execution mode."""

    rc: int
    matches_pin: bool
    payload: str
    check_mode: bool


_RPM_PROBES = st.builds(
    RpmProbe,
    rc=st.integers(min_value=0, max_value=255),
    matches_pin=st.booleans(),
    payload=st.text(max_size=40),
    check_mode=st.booleans(),
)


def _set_fact_expression(tasks: list[YamlTask]) -> str:
    """Return the role's actual pending-install expression."""
    task = find_yaml_task(tasks, NEEDS_INSTALL_TASK)
    set_fact = task["ansible.builtin.set_fact"]
    assert isinstance(set_fact, dict), "the role must define its install decision"
    expression = set_fact.get("bash_completion_needs_install")
    assert isinstance(expression, str), (
        "the install decision must be a Jinja expression"
    )
    return expression


def _when_expression(tasks: list[YamlTask], task_name: str) -> str:
    """Return the condition from the named role task or block."""
    expression = find_yaml_task(tasks, task_name).get("when")
    assert isinstance(expression, str), f"{task_name} must have a state guard"
    return expression


@pytest.fixture(scope="module")
def state_templates() -> tuple[Template, Template, Template, Template]:
    """Compile the role's install and transition conditions once."""
    tasks = load_yaml_tasks(BASH_COMPLETION_TASKS)
    environment = Environment(autoescape=True)
    needs_install = environment.from_string(_set_fact_expression(tasks))
    check_report = environment.from_string(
        f"{{{{ {_when_expression(tasks, CHECK_MODE_REPORT_TASK)} }}}}"
    )
    install = environment.from_string(
        f"{{{{ {_when_expression(tasks, INSTALL_BLOCK)} }}}}"
    )
    verify = environment.from_string(
        f"{{{{ {_when_expression(tasks, VERIFY_TASK)} }}}}"
    )
    return needs_install, check_report, install, verify


def _renders_true(template: Template, **context: object) -> bool:
    """Render a boolean Jinja expression and normalise its text result."""
    return template.render(**context).strip() == "True"


def _decide(
    templates: tuple[Template, Template, Template, Template],
    rc: int,
    stdout: str,
    check_mode: bool,
) -> tuple[bool, bool, bool, bool]:
    """Evaluate the role's pending-install and transition conditions."""
    needs_template, check_report_template, install_template, verify_template = templates
    needs_install = _renders_true(
        needs_template,
        bash_completion_installed={"rc": rc, "stdout": stdout},
        bash_completion_evr=PINNED_EVR,
    )
    context = {
        "ansible_check_mode": check_mode,
        "bash_completion_needs_install": needs_install,
    }
    return (
        needs_install,
        _renders_true(check_report_template, **context),
        _renders_true(install_template, **context),
        _renders_true(verify_template, **context),
    )


@example(probe=RpmProbe(1, True, "absent", True))
@example(probe=RpmProbe(0, True, "matching", False))
@example(probe=RpmProbe(0, False, "mismatched", True))
@example(probe=RpmProbe(2, False, "failed", False))
@given(probe=_RPM_PROBES)
def test_bash_completion_rpm_probe_drives_expected_transitions(
    state_templates: tuple[Template, Template, Template, Template],
    probe: RpmProbe,
) -> None:
    """Generated RPM results preserve the role's install and verify contract."""
    stdout = PINNED_EVR if probe.matches_pin else f"mismatched-{probe.payload}"
    needs_install, check_report, install, verify = _decide(
        state_templates, probe.rc, stdout, probe.check_mode
    )
    expected_needs_install = probe.rc != 0 or stdout != PINNED_EVR

    assert needs_install is expected_needs_install, (
        "an absent, failed, or mismatched RPM probe must require the pinned RPM"
    )
    assert check_report is (expected_needs_install and probe.check_mode), (
        "check mode must report only a pending bash-completion installation"
    )
    assert install is (expected_needs_install and not probe.check_mode), (
        "a real run must install only when the RPM probe is not already pinned"
    )
    assert verify is not (probe.check_mode and expected_needs_install), (
        "verification must skip only while check mode leaves an install pending"
    )
