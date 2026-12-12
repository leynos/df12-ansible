"""Regression tests that the Weave role follows whatever pin it is given.

Every pin-dependent expression in ``rust_crates/tasks/weave.yml`` is rendered
or evaluated with the real pin and with a synthetic one. A template that
hard-codes the current release instead of reading ``rust_crates_weave_version``
passes for the real pin but fails for the synthetic one, so these tests catch
it before a bump.
"""

from __future__ import annotations

import re
import typing as typ
from pathlib import Path

import pytest
from jinja2 import Environment, StrictUndefined
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks, task_module
from weave_pin import WEAVE_PIN

RUST_TASKS = Path(__file__).resolve().parents[1] / (
    "ansible/ansible_collections/df12/workstation/roles/rust_crates/tasks/weave.yml"
)
SYNTHETIC_PIN = "9.9.9"
PINS = (WEAVE_PIN, SYNTHETIC_PIN)
CRATES = ("weave-cli", "weave-driver")
# Tasks that derive their provenance pattern and expected version from vars.
DECISION_TASKS = (
    "Report Weave crate install decision",
    "Install pinned Weave crates from GitHub",
)
VERSION_CHECKS = (
    (
        "Verify installed Weave executable versions",
        "rust_crates_weave_verified_version",
    ),
    ("Verify Weave versions on the managed PATH", "rust_crates_weave_path_version"),
)


def _other_pin(pin: str) -> str:
    """Return the parametrized pin that *pin* is not."""
    return SYNTHETIC_PIN if pin == WEAVE_PIN else WEAVE_PIN


def _task(name: str) -> dict[str, object]:
    """Return the named task from the role's Weave task file."""
    return find_yaml_task(load_yaml_tasks(RUST_TASKS), name)


def _environment() -> Environment:
    """Construct a strict Jinja evaluator matching the role's expressions."""
    return Environment(autoescape=True, undefined=StrictUndefined)


def _render_var(task_name: str, variable: str, **context: object) -> str:
    """Render one task variable with *context* and return the bare string."""
    template = typ.cast("dict[str, str]", _task(task_name)["vars"])[variable]
    return _environment().from_string(template).render(**context).strip()


def _source_line(crate: str, pin: str) -> str:
    """Return a converged Cargo provenance line for *crate* at *pin*."""
    return (
        f"{crate} v{pin} (https://github.com/Ataraxy-Labs/weave.git"
        f"?tag=v{pin}#abc1234):"
    )


@pytest.mark.parametrize("task_name", DECISION_TASKS)
@pytest.mark.parametrize("crate", CRATES)
@pytest.mark.parametrize("pin", PINS)
def test_provenance_pattern_follows_the_pin(
    pin: str, crate: str, task_name: str
) -> None:
    """The rendered pattern accepts the given pin's tag and rejects any other."""
    pattern = _render_var(
        task_name,
        "rust_crates_weave_install_pattern",
        item=crate,
        rust_crates_weave_version=pin,
    )
    assert re.search(pattern, _source_line(crate, pin)), (
        f"{task_name} must accept {crate} tagged v{pin} when pinned to {pin}"
    )
    assert not re.search(pattern, _source_line(crate, _other_pin(pin))), (
        f"{task_name} must reject {crate} at another tag when pinned to {pin}"
    )


@pytest.mark.parametrize("task_name", DECISION_TASKS)
@pytest.mark.parametrize(
    ("crate", "binary"), [("weave-cli", "weave"), ("weave-driver", "weave-driver")]
)
@pytest.mark.parametrize("pin", PINS)
def test_expected_version_follows_the_pin(
    pin: str, crate: str, binary: str, task_name: str
) -> None:
    """The executable version the guard expects is the given pin."""
    expected = _render_var(
        task_name,
        "rust_crates_weave_expected_version",
        item=crate,
        rust_crates_weave_version=pin,
    )
    assert expected == f"{binary} {pin}", (
        f"{task_name} must expect {binary} {pin}, not {expected!r}"
    )


@pytest.mark.parametrize("pin", PINS)
def test_rendered_install_tag_follows_the_pin(pin: str) -> None:
    """The rendered install command requests exactly the given pin's tag."""
    argv = typ.cast(
        "list[str]",
        task_module(_task(DECISION_TASKS[1]), "ansible.builtin.command")["argv"],
    )
    rendered = [
        _environment()
        .from_string(argument)
        .render(
            item="weave-cli",
            ansible_env={"HOME": "/home/operator"},
            rust_crates_weave_version=pin,
        )
        for argument in argv
    ]
    tag = rendered[rendered.index("--tag") + 1]
    assert tag == f"v{pin}", f"the install must request tag v{pin}, not {tag!r}"


def _check_fails(task_name: str, register: str, pin: str, reported: str) -> bool:
    """Evaluate a version check's ``failed_when`` for ``weave <reported>``."""
    expression = typ.cast("str", _task(task_name)["failed_when"])
    probe = {"rc": 0, "stdout": f"weave {reported}\n"}
    context = {"item": "weave", "rust_crates_weave_version": pin, register: probe}
    return bool(_environment().compile_expression(expression)(**context))


@pytest.mark.parametrize(("task_name", "register"), VERSION_CHECKS)
@pytest.mark.parametrize("pin", PINS)
def test_version_checks_follow_the_pin(pin: str, task_name: str, register: str) -> None:
    """Post-install and PATH checks accept the given pin and reject any other."""
    assert not _check_fails(task_name, register, pin, pin), (
        f"{task_name} must accept weave {pin} when pinned to {pin}"
    )
    assert _check_fails(task_name, register, pin, _other_pin(pin)), (
        f"{task_name} must reject weave {_other_pin(pin)} when pinned to {pin}"
    )
