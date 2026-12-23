"""The role refuses a path that the cleaner's unit file cannot carry.

A newline or a carriage return would split a unit line, systemd rejects a line
holding a Unicode noncharacter, and the other control characters have no place
in a configured path. The production ``unit_paths.yml`` runs here through
``RoleHarness``; its condition is also checked against generated text.
"""

from __future__ import annotations

import functools
import shutil
import typing as typ
import unicodedata

import pytest
from ansible_runner import interface
from hypothesis import given, settings
from hypothesis import strategies as st
from role_harness import RoleHarness, RoleHarnessConfig
from rust_cleanup_role_support import ROLE, evaluate
from test_yaml_task_utils import load_yaml_tasks, task_module

if typ.TYPE_CHECKING:
    from pathlib import Path

    from role_harness.runner_models import RoleResult

_TASKS = ROLE / "tasks/unit_paths.yml"
_PATHS = (
    "rust_cleanup_entrypoint",
    "rust_cleanup_config_path",
    "rust_cleanup_cargo_shim_path",
)


def is_supported(character: str) -> bool:
    """Say whether a unit line can carry ``character`` in a path.

    This is the supported alphabet: every Unicode character except control
    characters other than tab, surrogates and noncharacters.

    Returns
    -------
    bool
        True for a supported character.
    """
    code = ord(character)
    if character == "\t":
        return True
    noncharacter = 0xFDD0 <= code <= 0xFDEF or code & 0xFFFE == 0xFFFE
    return unicodedata.category(character) not in {"Cc", "Cs"} and not noncharacter


def _keep_message(messages: list[str] | None, event: dict[str, object]) -> bool:
    """Keep the message of a failed event and let the runner carry on."""
    data = typ.cast("dict[str, typ.Any]", event.get("event_data", {}))
    message = data.get("res", {}).get("msg")
    if messages is not None and str(event.get("event")).endswith("failed"):
        messages.append(str(message))
    return True


def _converge(
    base: Path, messages: list[str] | None = None, **variables: object
) -> RoleResult:
    """Run the production path check as a fixture role.

    Failure messages are appended to ``messages``; the harness result does not
    carry them.
    """
    collections = base / "ansible_collections"
    role = collections / "dev_env_rocky_tests/role_harness/roles/paths_fixture"
    (role / "tasks").mkdir(parents=True)
    shutil.copy(_TASKS, role / "tasks/main.yml")
    harness = RoleHarness(
        base / "runner",
        "dev_env_rocky_tests.role_harness.paths_fixture",
        config=RoleHarnessConfig(
            collections_path=collections,
            repo_root=base,
            runner_run=functools.partial(
                interface.run,
                event_handler=functools.partial(_keep_message, messages),
            ),
        ),
    )
    defaults = {name: f"/home/test/{name}" for name in _PATHS}
    return harness.converge({
        **defaults,
        "rust_cleanup_manage_scan_roots": True,
        "rust_cleanup_lease_cargo": True,
        **variables,
    })


@pytest.mark.parametrize("name", _PATHS)
def test_a_newline_in_a_rendered_path_is_refused(tmp_path: Path, name: str) -> None:
    """Each path written into the unit is checked, and the failure names it.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory supplied by pytest.
    name : str
        The variable holding the bad path.
    """
    messages: list[str] = []

    result = _converge(
        tmp_path, messages, **{name: "/home/test/a\nExecStart=/bin/false"}
    )

    assert not result.is_successful(), result
    assert any(message.startswith(f"{name} holds a ") for message in messages), messages


def test_a_tab_and_unrendered_paths_are_accepted(tmp_path: Path) -> None:
    """A tab is carried, and a path the unit will not hold is not checked.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory supplied by pytest.
    """
    result = _converge(
        tmp_path,
        rust_cleanup_entrypoint="/home/test/a\tb",
        rust_cleanup_manage_scan_roots=False,
        rust_cleanup_config_path="/a\nb",
        rust_cleanup_lease_cargo=False,
        rust_cleanup_cargo_shim_path="/a\nb",
    )

    assert result.is_successful(), result


@settings(max_examples=300, deadline=None, database=None)
@given(
    text=st.text(
        alphabet=st.one_of(
            st.characters(),
            st.sampled_from("\x00\t\n\r\x1f\x7f\x9f\ud800\ufdd0\ufffe\U0010ffff"),
        ),
        max_size=8,
    )
)
def test_the_condition_refuses_exactly_the_unsupported_characters(text: str) -> None:
    """The assertion holds for a path exactly when all of it is supported.

    Parameters
    ----------
    text : str
        Generated path tail.
    """
    (task,) = load_yaml_tasks(_TASKS)
    conditions = task_module(task, "ansible.builtin.assert")["that"]
    assert conditions, "the assertion has no condition"
    variables = {
        **typ.cast("dict[str, object]", task.get("vars", {})),
        "item": {"name": "rust_cleanup_entrypoint", "path": f"/{text}"},
    }

    accepted = all(
        evaluate(clause, variables) for clause in typ.cast("list", conditions)
    )

    assert accepted == all(map(is_supported, text)), repr(text)
