"""Bounded property tests for the strict fake engine model.

The example-based tests cover named commands and refusals. These bounded
Hypothesis examples check the transition model for both engine units, observe
the reference state after every transition, and assert that each generated
refusal changes neither the state file nor the complete violation log.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
from pathlib import Path

from agent_tools_fake_systemctl import (
    ENGINE_LIVENESS_TIMER,
    ENGINE_UNIT,
    FAKE_SYSTEMCTL_LOG_ENV,
    FAKE_SYSTEMCTL_STATE_ENV,
    FAKE_SYSTEMCTL_STATE_FILE,
    FakeEngineModel,
    FakeSystemctlOptions,
)
from agent_tools_fake_systemctl_factory import (
    read_systemctl_violations,
    write_fake_systemctl,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

_LIFECYCLE = ("start", "stop", "enable", "disable")
_UNITS = (ENGINE_UNIT, ENGINE_LIVENESS_TIMER)
_UNMODELLED_COMMANDS = ("cat", "list-units", "mask", "show-environment")
_PROPERTY_SETTINGS = settings(
    max_examples=15,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)


@dataclasses.dataclass(frozen=True, slots=True)
class _Refusal:
    """One generated refusal case.

    Parameters
    ----------
    kind : str
        ``absent``, ``mixed`` or ``unmodelled``.
    argv : tuple[str, ...]
        Leading argument vector for the refusal.
    other : tuple[str, ...]
        Unmodelled unit names for a mixed target list.
    """

    kind: str
    argv: tuple[str, ...] = ()
    other: tuple[str, ...] = ()


_OTHER_UNITS = st.lists(
    st.from_regex(r"[a-z]+\.service", fullmatch=True).filter(
        lambda name: name not in _UNITS
    ),
    min_size=1,
    max_size=3,
)
_REFUSALS = st.one_of(
    st.sampled_from(_LIFECYCLE).map(lambda command: _Refusal("absent", (command,))),
    _OTHER_UNITS.map(lambda names: _Refusal("mixed", other=tuple(names))),
    st.sampled_from(_UNMODELLED_COMMANDS).map(
        lambda command: _Refusal("unmodelled", (command,))
    ),
)


def _present_fake(
    tmp_path: Path,
) -> tuple[Path, dict[str, str], dict[str, Path], Path]:
    """Install a strict fake manager with both unit files present."""
    units = {name: tmp_path / "fixture" / name for name in _UNITS}
    for path in units.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("[Service]\nExecStart=/bin/true\n", encoding="utf-8")
    fake_bin = tmp_path / "fake-bin"
    violations = tmp_path / "violations.jsonl"
    # Each Hypothesis example starts from an empty violation log.
    violations.unlink(missing_ok=True)
    write_fake_systemctl(
        fake_bin,
        tmp_path / "systemctl.jsonl",
        options=FakeSystemctlOptions(
            engine_model=FakeEngineModel(
                unit_files={name: str(path) for name, path in units.items()},
                violations_log=str(violations),
            )
        ),
    )
    environment = {
        **os.environ,
        FAKE_SYSTEMCTL_LOG_ENV: str(tmp_path / "systemctl.jsonl"),
        FAKE_SYSTEMCTL_STATE_ENV: str(fake_bin / FAKE_SYSTEMCTL_STATE_FILE),
    }
    return fake_bin, environment, units, violations


def _invoke(
    fake_bin: Path,
    environment: dict[str, str],
    *args: str,
) -> subprocess.CompletedProcess[str]:
    """Run the installed fake manager with *args*."""
    return subprocess.run(
        [sys.executable, str(fake_bin / "systemctl"), *args],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def _assert_state(
    fake_bin: Path,
    environment: dict[str, str],
    unit: str,
    expected: tuple[bool, bool],
) -> None:
    """Require the fake to report the reference runtime and enablement."""
    shown = _invoke(fake_bin, environment, "show", unit)
    active_line = f"ActiveState={'active' if expected[0] else 'inactive'}"
    enabled_line = f"UnitFileState={'enabled' if expected[1] else 'disabled'}"
    assert active_line in shown.stdout, shown.stdout
    assert enabled_line in shown.stdout, shown.stdout


def _refusal_argv(unit: str, refusal: _Refusal) -> tuple[str, ...]:
    """Return the argument vector for one generated refusal case.

    Returns
    -------
    tuple[str, ...]
        The command, the modelled unit and any unmodelled targets.
    """
    match refusal.kind:
        case "absent":
            return (*refusal.argv, unit)
        case "mixed":
            return ("stop", unit, *refusal.other)
        case _:
            return (*refusal.argv, unit)


@_PROPERTY_SETTINGS
@given(
    unit=st.sampled_from(_UNITS),
    commands=st.lists(st.sampled_from(_LIFECYCLE), max_size=8),
)
def test_lifecycle_transitions_match_a_last_writer_model(
    tmp_path: Path, unit: str, commands: list[str]
) -> None:
    """The reported state follows the last state-setting command, every time."""
    fake_bin, environment, _units, _violations = _present_fake(tmp_path)
    active = unit == ENGINE_UNIT
    enabled = True
    _assert_state(fake_bin, environment, unit, (active, enabled))
    for command in commands:
        result = _invoke(fake_bin, environment, command, unit)
        assert result.returncode == 0, result.stderr
        match command:
            case "enable":
                enabled = True
            case "disable":
                enabled = False
            case "start":
                active = True
            case _:
                active = False
        _assert_state(fake_bin, environment, unit, (active, enabled))


@_PROPERTY_SETTINGS
@given(
    unit=st.sampled_from(_UNITS),
    commands=st.lists(st.sampled_from(_LIFECYCLE), max_size=8),
    refusal=_REFUSALS,
)
def test_a_refusal_preserves_persisted_state(
    tmp_path: Path, unit: str, commands: list[str], refusal: _Refusal
) -> None:
    """Every generated refusal preserves state and records one exact violation."""
    fake_bin, environment, units, violations = _present_fake(tmp_path)
    for command in commands:
        result = _invoke(fake_bin, environment, command, unit)
        assert result.returncode == 0, result.stderr
    state_path = fake_bin / FAKE_SYSTEMCTL_STATE_FILE
    before = state_path.read_bytes()
    if refusal.kind == "absent":
        units[unit].unlink()
    argv = _refusal_argv(unit, refusal)

    result = _invoke(fake_bin, environment, *argv)

    assert result.returncode != 0, f"{refusal.kind} refusal must fail"
    assert state_path.read_bytes() == before, "a refusal must not rewrite state"
    recorded = read_systemctl_violations(violations)
    assert [entry["argv"] for entry in recorded] == [list(argv)], (
        f"the refusal must be recorded exactly once; got {recorded!r}"
    )
