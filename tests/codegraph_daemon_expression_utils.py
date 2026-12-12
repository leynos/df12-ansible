"""Evaluate the CodeGraph engine role's own Jinja expressions in tests.

The ``agent_tools`` role validates its resource limits and gates its lifecycle
with Jinja expressions in ``codegraph_engine.yml``. The suites that check those
expressions against an independent model share this evaluator, so the role's
real text is exercised without an Ansible run and without each suite restating
the engine setup.
"""

import collections.abc as cabc
import functools
import re

import jinja2
from conftest import REPO_ROOT
from test_yaml_task_utils import YamlTask, load_yaml_tasks

CODEGRAPH_DAEMON_TASKS = REPO_ROOT / (
    "ansible/ansible_collections/df12/workstation/roles/agent_tools"
    "/tasks/codegraph_engine.yml"
)

_ENVIRONMENT = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=True)


def _regex_test(value: object, *args: object, **options: object) -> bool:
    """Mirror Ansible's ``regex`` test, which dispatches on ``match_type``.

    The variadic signature fits Jinja's typed test registry while accepting
    the ``pattern`` argument and ``match_type`` keyword the role passes.

    Returns
    -------
    bool
        Whether the pattern matched *value* under the requested match type.

    Raises
    ------
    TypeError
        Raised when the pattern or ``match_type`` is not a string.
    """
    pattern, match_type = args[0], options.get("match_type", "search")
    if not isinstance(pattern, str) or not isinstance(match_type, str):
        msg = f"the regex test needs string operands, got {args!r} and {options!r}"
        raise TypeError(msg)
    return bool(getattr(re.compile(pattern), match_type)(str(value)))


def _search_test(value: object, pattern: object) -> bool:
    """Mirror Ansible's ``search`` test, which reports a match anywhere.

    Returns
    -------
    bool
        Whether *pattern* matches anywhere in *value*.

    Raises
    ------
    TypeError
        Raised when the pattern is not a string.
    """
    if not isinstance(pattern, str):
        msg = f"the search test needs a string pattern, got {pattern!r}"
        raise TypeError(msg)
    return re.search(pattern, str(value)) is not None


def _bool_filter(value: object) -> bool:
    """Mirror Ansible's ``bool`` filter for the values these plays pass.

    Returns
    -------
    bool
        The truthiness Ansible's filter would report for *value*.
    """
    if isinstance(value, str):
        return value.strip().lower() not in {"", "false", "no", "off", "0"}
    return bool(value)


_ENVIRONMENT.tests["regex"] = _regex_test
_ENVIRONMENT.tests["search"] = _search_test
_ENVIRONMENT.filters["bool"] = _bool_filter


@functools.cache
def daemon_tasks() -> list[YamlTask]:
    """Return the CodeGraph engine lifecycle tasks, parsed on first use.

    Returns
    -------
    list[YamlTask]
        The tasks of ``codegraph_engine.yml`` in document order.
    """
    return load_yaml_tasks(CODEGRAPH_DAEMON_TASKS)


@functools.cache
def _compile(expression: str) -> cabc.Callable[..., object]:
    """Compile one role expression into a callable.

    Returns
    -------
    collections.abc.Callable[..., object]
        A callable taking the expression's variables as keyword arguments.
    """
    return _ENVIRONMENT.compile_expression(expression, undefined_to_none=False)


def expression_text(value: object) -> str:
    """Return one role template without its interpolation braces.

    Parameters
    ----------
    value
        A role value holding a Jinja expression, with or without ``{{ }}``.

    Returns
    -------
    str
        The expression text the evaluator compiles.
    """
    text = str(value).strip()
    if text.startswith("{{") and text.endswith("}}"):
        return text[2:-2].strip()
    return text


def evaluate_value(expression: str, **variables: object) -> object:
    """Return the value of the role's *expression* for *variables*.

    Parameters
    ----------
    expression
        A Jinja expression taken from a role task.
    **variables
        The role variables the expression reads.

    Returns
    -------
    object
        The expression's value, not merely its truthiness. Tests that compare
        a composed pattern, such as the swap size forms, need the list.
    """
    return _compile(expression)(**variables)


def evaluate(expression: str, **variables: object) -> bool:
    """Return whether the role's *expression* holds for *variables*.

    Parameters
    ----------
    expression
        A Jinja expression taken from a role task.
    **variables
        The role variables the expression reads.

    Returns
    -------
    bool
        The truthiness of the evaluated expression.
    """
    return bool(evaluate_value(expression, **variables))
