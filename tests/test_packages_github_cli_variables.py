"""Every variable the packages role's GitHub CLI tasks touch carries its prefix.

The check collects the names a task registers, sets, or references in a
template or condition, so renaming a result without its prefix is caught
whether or not the new name looks like one of the role's defaults.
"""

import collections.abc as cabc
from pathlib import Path

from jinja2 import Environment, meta
from test_yaml_task_utils import (
    YamlTask,
    iter_yaml_tasks,
    load_yaml_mapping,
    load_yaml_tasks,
)

ROLE = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/packages"
)
ROLE_PREFIX = "packages_"
# Variables Ansible provides, not the role. `ansible_*` covers the magic and
# fact variables; `item` is the loop variable.
PROVIDED_NAMES = frozenset({"item"})
PROVIDED_PREFIX = "ansible_"
# Keys whose value is a bare expression rather than a template.
EXPRESSION_KEYS = ("when", "until", "changed_when", "failed_when", "that")
ENVIRONMENT = Environment(autoescape=True)
# Ansible's own filters and tests, stubbed so a template that uses them parses.
# Nothing is ever rendered, so the stubs only have to exist.
for _filter in ("bool", "regex_replace", "to_json"):
    ENVIRONMENT.filters[_filter] = lambda value, *_args: value
for _test in ("version", "succeeded"):
    ENVIRONMENT.tests[_test] = lambda *_args: True


def _expression_sources(task: YamlTask) -> list[str]:
    """Return the template sources a task's expression-valued keys hold."""
    sources: list[str] = []
    values: list[object] = [task.get(key) for key in EXPRESSION_KEYS]
    module_args = [v for v in task.values() if isinstance(v, dict)]
    values.extend(args.get("that") for args in module_args)
    for value in values:
        items = value if isinstance(value, list) else [value]
        sources.extend(f"{{{{ {item} }}}}" for item in items if isinstance(item, str))
    return sources


def _template_sources(value: object) -> cabc.Iterator[str]:
    """Yield every string under *value* that holds Jinja syntax."""
    match value:
        case str() if "{{" in value or "{%" in value:
            yield value
        case dict():
            for item in value.values():
                yield from _template_sources(item)
        case list():
            for item in value:
                yield from _template_sources(item)


def referenced_names(tasks: list[YamlTask]) -> set[str]:
    """Return every variable name the tasks register, set, or reference."""
    names: set[str] = set()
    for task in iter_yaml_tasks(tasks):
        register = task.get("register")
        if isinstance(register, str):
            names.add(register)
        facts = task.get("ansible.builtin.set_fact")
        if isinstance(facts, dict):
            names.update(facts)
        sources = [*_expression_sources(task), *_template_sources(task)]
        for source in sources:
            names |= meta.find_undeclared_variables(ENVIRONMENT.parse(source))
    return names


def unprefixed(names: set[str]) -> set[str]:
    """Return the names that neither carry the role prefix nor come from Ansible."""
    return {
        name
        for name in names
        if not name.startswith((ROLE_PREFIX, PROVIDED_PREFIX))
        and name not in PROVIDED_NAMES
    }


def test_every_name_the_gh_tasks_touch_is_role_prefixed() -> None:
    """Registered, set and referenced names all carry the role prefix."""
    tasks = load_yaml_tasks(ROLE / "tasks/github_cli.yml")
    names = referenced_names(tasks)
    assert "packages_gh_installed" in names, "the collection must see registered names"
    assert "packages_gh_minimum_version" in names, "and referenced defaults"
    assert unprefixed(names) == set(), (
        "only role-prefixed or Ansible-provided names may appear"
    )


def test_every_default_is_role_prefixed() -> None:
    """The role defaults all carry the role prefix."""
    defaults = load_yaml_mapping(ROLE / "defaults/main.yml")
    assert unprefixed(set(defaults)) == set(), "defaults must be role-prefixed"


def test_a_renamed_register_is_detected() -> None:
    """Renaming a result and its readers without the prefix must fail the check."""
    renamed: list[YamlTask] = [
        {
            "name": "Query",
            "ansible.builtin.command": {"argv": ["rpm", "-q", "gh"]},
            "register": "gh_installed_version",
        },
        {
            "name": "Assert",
            "ansible.builtin.assert": {"that": ["gh_installed_version.rc == 0"]},
            "when": "not ansible_check_mode",
        },
    ]
    assert unprefixed(referenced_names(renamed)) == {"gh_installed_version"}, (
        "a name without the role prefix must be reported, Ansible's must not"
    )


def test_a_renamed_set_fact_and_template_reference_are_detected() -> None:
    """Facts and template references are collected too."""
    renamed: list[YamlTask] = [
        {"name": "Fact", "ansible.builtin.set_fact": {"observable": "{{ true }}"}},
        {
            "name": "Use",
            "ansible.builtin.debug": {"msg": "{{ observable and other_thing }}"},
        },
    ]
    assert unprefixed(referenced_names(renamed)) == {"observable", "other_thing"}, (
        "set_fact keys and template references must both be checked"
    )
