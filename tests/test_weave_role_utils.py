"""Shared evaluators for the Weave role's static and property contracts.

The role keeps its policy in Jinja inside ``tasks/*.yml``. These helpers load
those task files and evaluate their actual expressions with Ansible's shipped
tests and filters, so ``test_weave_activation`` and
``test_weave_enrolment_properties`` cannot disagree with the play about what an
expression means. Nothing here executes Ansible.
"""

import typing as typ
from pathlib import Path

from ansible.plugins.filter.core import regex_escape, regex_replace
from ansible.plugins.test.core import match as regex_match
from ansible.plugins.test.core import search as regex_search
from jinja2 import Environment, StrictUndefined
from test_yaml_task_utils import (
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ansible/ansible_collections/df12/workstation/roles/weave"
ATTRIBUTES_TASKS = ROLE / "tasks/attributes.yml"
LEGACY_TASKS = ROLE / "tasks/legacy.yml"
PATH_TASKS = ROLE / "tasks/path.yml"
VALIDATE_NAME = "Validate the user-wide Weave enrolment extensions"
ENROL_NAME = "Enrol reviewed file types in Weave user-wide"


def environment() -> Environment:
    """Construct a strict Jinja evaluator for the role's own expressions.

    Returns
    -------
    Environment
        An evaluator that rejects undefined variables and registers Ansible's
        ``match``, ``search``, ``regex_replace`` and ``regex_escape``.
    """
    evaluator = Environment(
        autoescape=False, undefined=StrictUndefined, trim_blocks=True
    )
    # Register Ansible's shipped implementations rather than re-deriving their
    # semantics, so these tests cannot disagree with the play.
    evaluator.tests["match"] = regex_match
    evaluator.tests["search"] = regex_search
    evaluator.filters["regex_replace"] = regex_replace
    evaluator.filters["regex_escape"] = regex_escape
    return evaluator


def evaluate(expression: str, context: dict[str, object]) -> object:
    """Evaluate one ``{{ … }}`` or bare Ansible expression.

    Parameters
    ----------
    expression : str
        The expression, optionally wrapped in ``{{ }}``.
    context : dict[str, object]
        The variables it may reference.

    Returns
    -------
    object
        The evaluated value.
    """
    body = expression.strip().removeprefix("{{").removesuffix("}}")
    return environment().compile_expression(body)(**context)


def with_task_vars(
    task: dict[str, object], context: dict[str, object]
) -> dict[str, object]:
    """Extend *context* with the task's own evaluated ``vars``.

    Parameters
    ----------
    task : dict[str, object]
        A task that declares ``vars``.
    context : dict[str, object]
        The variables already in scope.

    Returns
    -------
    dict[str, object]
        A copy of *context* with each task variable evaluated in order.
    """
    resolved = dict(context)
    for name, expression in typ.cast("dict[str, str]", task["vars"]).items():
        resolved[name] = evaluate(expression, resolved)
    return resolved


def role_vars() -> dict[str, object]:
    """Return the role's high-precedence ``vars/main.yml`` as literal values."""
    return load_yaml_mapping(ROLE / "vars/main.yml")


def role_variables() -> dict[str, object]:
    """Return the role defaults and vars as literal values."""
    return {**load_yaml_mapping(ROLE / "defaults/main.yml"), **role_vars()}


def attributes_task(name: str) -> dict[str, object]:
    """Return the task called *name* from the enrolment task file."""
    return find_yaml_task(load_yaml_tasks(ATTRIBUTES_TASKS), name)


def legacy_task(name: str) -> dict[str, object]:
    """Return the task called *name* from the legacy-removal task file."""
    return find_yaml_task(load_yaml_tasks(LEGACY_TASKS), name)


def validation_passes(extensions: object) -> bool:
    """Evaluate the role's extension validation for *extensions*.

    Parameters
    ----------
    extensions : object
        The value an operator supplies for ``weave_global_merge_extensions``.

    Returns
    -------
    bool
        Whether every assertion in the validation task holds.
    """
    task = attributes_task(VALIDATE_NAME)
    context = with_task_vars(
        task,
        {**role_vars(), "weave_global_merge_extensions": extensions},
    )
    constraints = typ.cast(
        "list[str]", task_module(task, "ansible.builtin.assert")["that"]
    )
    # Ansible stops at the first false constraint; so must this evaluation.
    return all(bool(evaluate(constraint, context)) for constraint in constraints)


def rendered_block(extensions: list[str]) -> list[str]:
    """Render the managed block's activation lines for *extensions*.

    Parameters
    ----------
    extensions : list[str]
        The enrolled extensions.

    Returns
    -------
    list[str]
        The non-empty lines the role's ``blockinfile`` task would write.
    """
    config = task_module(attributes_task(ENROL_NAME), "ansible.builtin.blockinfile")
    rendered = (
        environment()
        .from_string(typ.cast("str", config["block"]))
        .render(weave_global_merge_extensions=extensions)
    )
    return rendered.splitlines()
