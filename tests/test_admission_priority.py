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
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from role_harness.runner_models import FailedRoleResult
from test_admission_outcome_validation import _guard_harness, _task_event

if typ.TYPE_CHECKING:
    from role_harness import RoleHarness

PRIORITY_TASK = "Require a supported admission priority configuration"
# The lines the template adds when priority is `gating` and the bound is the
# default. Listed here rather than derived, so the test cannot approve a line
# only because the template emitted it.
PRIORITY_BLOCK = (
    "# Queue order. A request overtaken priority_max_bypass times is protected from",
    "# further overtaking, so gating work cannot starve the rest indefinitely.",
    'admission_priority = "gating"',
    "priority_max_bypass = 4",
)
PRIORITY_KEYS = ("admission_priority", "priority_max_bypass")
# The guard counts leading zeros towards this limit, as its task file explains.
MAX_BOUND_DIGITS = 19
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
    """Render the supervisor template as Ansible's template module does."""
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
    """Enabling priority adds the documented block and changes nothing else.

    The permitted lines are listed in ``PRIORITY_BLOCK``, not derived from the
    render, and each is removed once. An unrelated line added to the block, such
    as a second ``cache_outcomes_max_bytes`` assignment, therefore fails this
    test, and so does a repeated priority line.
    """
    off = _render().splitlines()
    remainder = _render(admission_priority="gating").splitlines()
    for line in PRIORITY_BLOCK:
        assert line in remainder, f"the block must contain {line!r}"
        remainder.remove(line)
    assert remainder == off, "only one copy of each listed priority line may differ"


@pytest.fixture
def priority_harness(tmp_path: Path) -> RoleHarness:
    """Run the production priority guard in a disposable role.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the disposable role.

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
        ("gating", "4".zfill(MAX_BOUND_DIGITS)),
    ],
    ids=(
        "off",
        "lower-bound",
        "upper-bound",
        "numeric-string",
        "longest-zero-padded-text",
    ),
)
def test_priority_validation_accepts_supported_values(
    tmp_path: Path, priority_harness: RoleHarness, priority: str, max_bypass: object
) -> None:
    """Let the supported switch and bound values reach role completion.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, where the runner writes its events.
    priority_harness : RoleHarness
        The isolated runner for the production priority guard.
    priority : str
        The ``admission_priority`` value under test.
    max_bypass : object
        The ``admission_priority_max_bypass`` value under test; it may be a
        number or the decimal text a site chain renders.
    """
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
        ("gating", "4".zfill(MAX_BOUND_DIGITS + 1)),
        ("off", 0),
        ("off", 1001),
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
        "zero-padded-past-the-digit-limit",
        "zero-bound-while-off",
        "bound-above-ceiling-while-off",
    ),
)
def test_priority_validation_rejects_unsupported_values(
    tmp_path: Path, priority_harness: RoleHarness, priority: str, max_bypass: object
) -> None:
    """Refuse an unsupported value before any file is written.

    The bound is checked while the policy is ``off`` as well, so a bad value is
    reported when it is set and not when the policy is later switched on.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, where the runner writes its events.
    priority_harness : RoleHarness
        The isolated runner for the production priority guard.
    priority : str
        The ``admission_priority`` value under test.
    max_bypass : object
        The ``admission_priority_max_bypass`` value under test; it may be a
        number or the decimal text a site chain renders.
    """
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


def _bypass_is_supported(max_bypass: str) -> bool:
    """Return whether the guard should accept this decimal text as a bound."""
    text = max_bypass.strip()
    return (
        text.isascii()
        and text.isdigit()
        and len(text) <= MAX_BOUND_DIGITS
        and 1 <= int(text) <= 1000
    )


@settings(
    max_examples=8,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(max_bypass=st.integers(min_value=-5, max_value=1005))
def test_every_generated_integer_bound_follows_the_documented_range(
    priority_harness: RoleHarness, max_bypass: int
) -> None:
    """Accept exactly the integers from 1 to 1000 as the bypass bound.

    Parameters
    ----------
    priority_harness : RoleHarness
        The isolated runner for the production priority guard.
    max_bypass : int
        A bound drawn from both sides of the documented range.
    """
    result = priority_harness.converge({
        "admission_priority": "gating",
        "admission_priority_max_bypass": max_bypass,
    })

    assert result.is_successful() == (1 <= max_bypass <= 1000), (
        "the guard must accept exactly 1 to 1000"
    )


@settings(
    max_examples=8,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    max_bypass=st.tuples(
        st.sampled_from(["", " ", "0", "0" * 15, "0" * 18, "0" * 19]),
        st.integers(min_value=0, max_value=1200),
        st.sampled_from(["", " ", "\t"]),
    ).map(lambda parts: f"{parts[0]}{parts[1]}{parts[2]}")
)
def test_every_generated_decimal_text_bound_follows_the_same_range(
    priority_harness: RoleHarness, max_bypass: str
) -> None:
    """Accept decimal text with padding or leading zeros by its numeric value.

    Parameters
    ----------
    priority_harness : RoleHarness
        The isolated runner for the production priority guard.
    max_bypass : str
        Decimal text, as a site chain renders it, with optional surrounding
        whitespace and leading zeros.
    """
    result = priority_harness.converge({
        "admission_priority": "gating",
        "admission_priority_max_bypass": max_bypass,
    })

    assert result.is_successful() == _bypass_is_supported(max_bypass), (
        f"the guard must apply the range to the text {max_bypass!r}"
    )
