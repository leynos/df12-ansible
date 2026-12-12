"""Property tests for the system role's journald size grammar and floor."""

from __future__ import annotations

import functools
import re
import typing as typ
from pathlib import Path

import jinja2
from ansible.module_utils.common.text.formatters import (
    human_to_bytes as ansible_human_to_bytes,
)
from hypothesis import given
from hypothesis import strategies as st
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks, task_module

REPO_ROOT = Path(__file__).resolve().parents[1]
JOURNALD_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/system/tasks/journald_validate.yml"
)
VALIDATION_TASK = "Validate the journald retention sizes"
HONOUR_TASK = "Require journald sizes systemd can honour"
FLOOR_TASK = "Require the journald size budget to cover twice the file size"
_SIZE_EXPRESSION = re.compile(r"item\.value is match\('(?P<pattern>.+)'\)")
_ACCEPTED_SIZE = st.builds(
    lambda digits, unit: f"{digits}{unit}",
    st.integers(min_value=1, max_value=99999).map(str),
    st.sampled_from(("", "K", "M", "G", "T")),
)


@functools.cache
def _declared_size_pattern() -> str:
    """Return the regex declared by the production size gate."""
    task = find_yaml_task(load_yaml_tasks(JOURNALD_TASKS), VALIDATION_TASK)
    expressions = typ.cast(
        "list[str]",
        task_module(task, "ansible.builtin.assert")["that"],
    )
    match = _SIZE_EXPRESSION.fullmatch(expressions[1])
    assert match is not None, expressions[1]
    return match.group("pattern")


@functools.cache
def _declared_honour_expressions() -> tuple[str, ...]:
    """Return the production systemd-bounds expressions."""
    task = find_yaml_task(load_yaml_tasks(JOURNALD_TASKS), HONOUR_TASK)
    return tuple(
        typ.cast(
            "list[str]",
            task_module(task, "ansible.builtin.assert")["that"],
        )
    )


@functools.cache
def _declared_floor_expression() -> str:
    """Return the production cross-field floor expression."""
    task = find_yaml_task(load_yaml_tasks(JOURNALD_TASKS), FLOOR_TASK)
    expressions = typ.cast(
        "list[str]",
        task_module(task, "ansible.builtin.assert")["that"],
    )
    return " ".join(expressions)


def _floor_holds(max_use: str, max_file_size: str) -> bool:
    """Evaluate the production floor expression for one size pair."""
    environment = jinja2.Environment(autoescape=False)
    environment.filters["human_to_bytes"] = ansible_human_to_bytes
    template = environment.from_string("{{ " + _declared_floor_expression() + " }}")
    rendered = template.render(
        system_journald_max_use=max_use,
        system_journald_max_file_size=max_file_size,
    )
    return rendered == "True"


def _honour_holds(max_use: str, max_file_size: str) -> bool:
    """Evaluate every production systemd-bounds expression for one pair."""
    environment = jinja2.Environment(autoescape=False)
    environment.filters["human_to_bytes"] = ansible_human_to_bytes
    for expression in _declared_honour_expressions():
        template = environment.from_string("{{ " + expression + " }}")
        rendered = template.render(
            system_journald_max_use=max_use,
            system_journald_max_file_size=max_file_size,
        )
        if rendered != "True":
            return False
    return True


@given(_ACCEPTED_SIZE)
def test_declared_size_grammar_accepts_generated_sizes(value: str) -> None:
    """Every generated decimal size with an optional unit is accepted."""
    assert re.match(_declared_size_pattern(), value), value


@given(_ACCEPTED_SIZE, _ACCEPTED_SIZE)
def test_declared_bounds_agree_with_systemd_limits(
    max_use: str, max_file_size: str
) -> None:
    """The production bounds match systemd's documented clamps."""
    max_use_bytes = ansible_human_to_bytes(max_use)
    file_bytes = ansible_human_to_bytes(max_file_size)
    expected = max_use_bytes >= 1024**2 and 512 * 1024 <= file_bytes <= 4 * 1024**3
    assert _honour_holds(max_use, max_file_size) is expected, (
        max_use,
        max_file_size,
    )


@given(_ACCEPTED_SIZE, _ACCEPTED_SIZE)
def test_declared_floor_agrees_with_converted_bytes(
    max_use: str, max_file_size: str
) -> None:
    """The production floor expression matches the byte comparison."""
    expected = ansible_human_to_bytes(max_use) >= 2 * ansible_human_to_bytes(
        max_file_size
    )
    assert _floor_holds(max_use, max_file_size) is expected, (
        max_use,
        max_file_size,
    )
