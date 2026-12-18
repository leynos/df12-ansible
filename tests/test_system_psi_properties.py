"""Property tests for the system role's PSI argument-list transformation.

The role decides what a boot source's argument list becomes with Jinja
expressions in ``tasks/psi_token_file.yml`` and recognises ``psi=1`` with
``system_psi_token_pattern``. Fixed examples cannot cover the space of argument
lists, so these tests render the production expressions over generated lists
and check the invariants that make the edit safe: ``psi=1`` present when
enabled, none when disabled, every unrelated argument kept in order, and a
second pass that changes nothing.
"""

from __future__ import annotations

import functools
import re
import typing as typ
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st
from jinja2.nativetypes import NativeEnvironment
from test_yaml_task_utils import find_yaml_task, load_yaml_mapping, load_yaml_tasks

ROLE_DIR = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/system"
)
FILE_TASKS = ROLE_DIR / "tasks/psi_token_file.yml"
ARGUMENTS_TASK = "Work out the source's argument list"
_PLAIN_ARGUMENTS = ("ro", "rhgb", "quiet", "crashkernel=auto", "foo=1", "psi")
_LOOKALIKES = ("psi=0", "psi=2", "psi=10", "psi=1x", "xpsi=1", "foo=psi=1", "psi=")
_ARGUMENT = st.sampled_from((*_PLAIN_ARGUMENTS, *_LOOKALIKES, "psi=1"))
_ARGUMENT_LISTS = st.lists(_ARGUMENT, max_size=12)


def _match(value: str, pattern: str) -> bool:
    """Mirror Ansible's ``match`` test: anchored at the start."""
    return re.match(pattern, value) is not None


def _search(value: str, pattern: str) -> bool:
    """Mirror Ansible's ``search`` test: anywhere in the value."""
    return re.search(pattern, value) is not None


def _is_true(value: object) -> bool:
    """Mirror Ansible's ``bool`` filter for the values these tests pass."""
    return value is True or str(value).lower() in {"true", "yes", "1"}


@functools.cache
def _environment() -> NativeEnvironment:
    """Return a Jinja environment with the Ansible tests and filters used."""
    environment = NativeEnvironment(autoescape=False)
    tests = typ.cast("dict[str, object]", environment.tests)
    tests["match"] = _match
    tests["search"] = _search
    environment.filters["bool"] = _is_true
    return environment


@functools.cache
def _variables() -> dict[str, object]:
    """Return the role's internal variables."""
    return load_yaml_mapping(ROLE_DIR / "vars/main.yml")


def _render(template: str, **context: object) -> object:
    """Render one production template string with the given variables."""
    return _environment().from_string(template).render(**context)


@functools.cache
def _arguments_template() -> str:
    """Return the production expression for the rewritten argument list."""
    task = find_yaml_task(load_yaml_tasks(FILE_TASKS), ARGUMENTS_TASK)
    facts = typ.cast("dict[str, str]", task["ansible.builtin.set_fact"])
    return str(facts["system_psi_source_arguments"])


def _rewrite(arguments: list[str], *, is_wanted: bool) -> list[str]:
    """Return the argument list the role would write for one source."""
    drop_pattern = _render(
        str(_variables()["system_psi_drop_pattern"]), system_psi_wanted=is_wanted
    )
    rewritten = _render(
        _arguments_template(),
        system_psi_current_arguments=arguments,
        system_psi_wanted=is_wanted,
        system_psi_drop_pattern=drop_pattern,
    )
    return typ.cast("list[str]", rewritten)


def _token_pattern() -> str:
    """Return the production ``psi=1`` recogniser."""
    return str(_variables()["system_psi_token_pattern"])


@given(arguments=_ARGUMENT_LISTS)
def test_enabling_adds_psi_once_and_drops_contradictions(arguments: list[str]) -> None:
    """Enabling adds ``psi=1`` only when absent and drops contradicting values.

    A duplicate the operator already wrote is left as it is: the role never
    rewrites an argument it finds in place.
    """
    rewritten = _rewrite(arguments, is_wanted=True)

    assert rewritten.count("psi=1") == max(1, arguments.count("psi=1")), rewritten
    assert not [
        item for item in rewritten if item.startswith("psi=") and item != "psi=1"
    ], f"a contradicting psi= value survived: {rewritten}"


@given(arguments=_ARGUMENT_LISTS)
def test_disabling_removes_only_the_psi_token(arguments: list[str]) -> None:
    """Disabling strips ``psi=1`` and keeps every other argument in order."""
    rewritten = _rewrite(arguments, is_wanted=False)

    assert "psi=1" not in rewritten, rewritten
    assert rewritten == [item for item in arguments if item != "psi=1"], (
        "disabling must remove psi=1 and nothing else"
    )


@given(arguments=_ARGUMENT_LISTS, is_wanted=st.booleans())
def test_unrelated_arguments_survive_in_order(
    arguments: list[str], *, is_wanted: bool
) -> None:
    """Arguments that are not ``psi=`` values are kept in their original order."""
    rewritten = _rewrite(arguments, is_wanted=is_wanted)

    assert [item for item in rewritten if not item.startswith("psi=")] == [
        item for item in arguments if not item.startswith("psi=")
    ], f"unrelated arguments changed: {arguments} -> {rewritten}"


@given(arguments=_ARGUMENT_LISTS, is_wanted=st.booleans())
def test_a_second_pass_changes_nothing(
    arguments: list[str], *, is_wanted: bool
) -> None:
    """Rewriting an already rewritten list is a no-op, so reruns converge."""
    once = _rewrite(arguments, is_wanted=is_wanted)

    assert _rewrite(once, is_wanted=is_wanted) == once, f"a second pass changed {once}"


@given(arguments=_ARGUMENT_LISTS)
def test_the_token_pattern_agrees_with_the_argument_list(
    arguments: list[str],
) -> None:
    """The recogniser sees ``psi=1`` as a whole argument, in both line forms."""
    pattern = _token_pattern()
    expected = "psi=1" in arguments

    assert _search(" ".join(arguments), pattern) is expected, arguments
    assert _search('args="' + " ".join(arguments) + '"', pattern) is expected, arguments
