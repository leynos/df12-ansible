"""Pin the admission role's opt-in priority settings.

The template tests render ``supervisor.toml.j2`` with Ansible's block trimming
and assert the configuration a package pin reads. The guard tests run the parsed
production task in an isolated role, as the outcome validation tests do.
"""

from __future__ import annotations

import tomllib
import typing as typ
from pathlib import Path

import jinja2
import pytest
import yaml
from admission_package_install import ADMISSION_ROLE
from role_harness.runner_models import FailedRoleResult
from test_admission_outcome_validation import _guard_harness, _task_event

if typ.TYPE_CHECKING:
    from role_harness import RoleHarness

PRIORITY_TASK = "Require a supported admission priority configuration"
PRIORITY_KEYS = ("admission_priority", "priority_max_bypass")
# Values the template reads that are not under test; the defaults file derives
# some of them from host facts, so the render fixes them instead.
BASE_CONTEXT: dict[str, object] = {
    "ansible_managed": "Ansible managed",
    "admission_device": "/dev/guild",
    "admission_slots": 2,
    "admission_compilers_slice": "buildlimits-compilers.slice",
    "admission_cancel_grace_seconds": 10,
    "admission_drain_timeout_seconds": 120,
    "admission_cache_mode": "sccache",
    "admission_cache_recovery": "starved",
    "admission_cache_outcomes": "off",
    "admission_sccache": "/usr/local/bin/sccache",
}


def _defaults() -> dict[str, object]:
    """Return the role's declared defaults."""
    path = ADMISSION_ROLE / "defaults/main.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _render(**overrides: object) -> str:
    """Render the supervisor template the way Ansible's template module does.

    Returns
    -------
    str
        The configuration text.
    """
    environment = jinja2.Environment(
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        keep_trailing_newline=True,
        autoescape=False,
    )
    source = (ADMISSION_ROLE / "templates/supervisor.toml.j2").read_text(
        encoding="utf-8"
    )
    priority = {
        "admission_priority": _defaults()["admission_priority"],
        "admission_priority_max_bypass": _defaults()["admission_priority_max_bypass"],
    }
    return environment.from_string(source).render(BASE_CONTEXT | priority | overrides)


def test_priority_defaults_stay_off_with_the_package_bypass_bound() -> None:
    """The role ships first-in, first-out admission and the package's bound."""
    defaults = _defaults()
    assert defaults["admission_priority"] == "off", "priority must be opt-in"
    assert defaults["admission_priority_max_bypass"] == 4, (
        "the default must match the package's own bypass bound"
    )


def test_priority_off_renders_no_priority_keys() -> None:
    """An older pin that predates the keys still reads the unchanged file."""
    rendered = _render()
    assert not any(key in rendered for key in PRIORITY_KEYS), rendered
    assert tomllib.loads(rendered).keys().isdisjoint(PRIORITY_KEYS), (
        "the parsed configuration must not carry a priority key"
    )


def test_priority_off_ignores_the_bypass_bound() -> None:
    """A bound set while the policy is off does not reach the file."""
    assert _render(admission_priority_max_bypass=9) == _render(), (
        "the bound must not be written while the switch is off"
    )


def test_priority_gating_renders_both_keys() -> None:
    """Enabling the policy writes the switch and the bound the package reads."""
    config = tomllib.loads(
        _render(admission_priority="gating", admission_priority_max_bypass=7)
    )
    assert config["admission_priority"] == "gating", "the switch must be written"
    assert config["priority_max_bypass"] == 7, "the bound must be written"


def test_priority_gating_changes_only_the_priority_block() -> None:
    """Enabling priority leaves every other rendered line as it was."""
    off = _render().splitlines()
    on = [
        line
        for line in _render(admission_priority="gating").splitlines()
        if line not in _priority_lines()
    ]
    assert on == off, "only the priority block may differ"


def _priority_lines() -> set[str]:
    """Return the exact lines the priority block adds when enabled."""
    added = set(_render(admission_priority="gating").splitlines()) - set(
        _render().splitlines()
    )
    assert any(line.startswith("admission_priority =") for line in added), added
    return added


@pytest.fixture
def priority_harness(tmp_path: Path) -> RoleHarness:
    """Run the production priority guard in a disposable role.

    Returns
    -------
    RoleHarness
        An isolated runner for the parsed priority task.
    """
    return _guard_harness(tmp_path, "priority_guard", (PRIORITY_TASK,))


@pytest.mark.parametrize(
    ("priority", "max_bypass"),
    [
        ("off", 4),
        ("gating", 1),
        ("gating", 1000),
        ("gating", "8"),
    ],
    ids=("off", "lower-bound", "upper-bound", "numeric-string"),
)
def test_priority_validation_accepts_supported_values(
    tmp_path: Path, priority_harness: RoleHarness, priority: str, max_bypass: object
) -> None:
    """Let the supported switch and bound values reach role completion."""
    result = priority_harness.converge({
        "admission_priority": priority,
        "admission_priority_max_bypass": max_bypass,
    })

    assert result.is_successful(), result
    event, _ = _task_event(tmp_path, PRIORITY_TASK, set())
    assert event == "runner_on_ok", "the production guard must run"


@pytest.mark.parametrize(
    ("priority", "max_bypass"),
    [
        ("fifo", 4),
        ("", 4),
        ("gating", 0),
        ("gating", -1),
        ("gating", 1001),
        ("gating", "4.5"),
        ("gating", True),
        ("gating", "9" * 5000),
    ],
    ids=(
        "unknown-policy",
        "empty-policy",
        "zero-bound",
        "negative-bound",
        "bound-above-ceiling",
        "fractional-bound",
        "boolean-bound",
        "overlong-digits",
    ),
)
def test_priority_validation_rejects_unsupported_values(
    tmp_path: Path, priority_harness: RoleHarness, priority: str, max_bypass: object
) -> None:
    """Refuse a value the package would reject, before any file is written."""
    result = priority_harness.converge({
        "admission_priority": priority,
        "admission_priority_max_bypass": max_bypass,
    })

    assert isinstance(result, FailedRoleResult), result
    event, task_result = _task_event(tmp_path, PRIORITY_TASK, set())
    assert event == "runner_on_failed", "the production guard must reject the input"
    assert "admission_priority must be off or gating" in str(
        task_result.get("msg", "")
    ), "the named validation task must explain the refusal"
