#!/usr/bin/env python3
"""Fake systemd manager for ``agent_tools`` role and launcher tests.

The fake answers user-scope queries for the Lody service and the retired
CodeGraph user unit, and system-scope queries for the dedicated CodeGraph
engine. A ``--user`` request for the engine is refused outright: the engine is
a system unit, so such a call can only come from a regression.

With an ``engine_model`` the fake becomes a strict fixture-owned manager: unit
presence comes from a fixture file, lifecycle transitions are persisted, and
commands outside the modelled set are recorded as violations and refused.
Without one it keeps the legacy fixed responses other suites rely on.
"""

import json
import os
import sys
import typing as typ
from pathlib import Path

from agent_tools_fake_systemctl_common import (
    CODEGRAPH_UNIT,
    ENGINE_LIVENESS_TIMER,
    ENGINE_UNIT,
    ENGINE_USER_SCOPE_MESSAGE,
    FAKE_SYSTEMCTL_LOG_ENV,
    FAKE_SYSTEMCTL_RUNTIME_ENV,
    FAKE_SYSTEMCTL_STATE_ENV,
    FAKE_SYSTEMCTL_STATE_FILE,
    LODY_UNIT,
    FakeEngineModel,
    FakeSystemctlOptions,
    FakeSystemctlState,
)
from agent_tools_fake_systemctl_engine import _engine_response
from agent_tools_fake_systemctl_factory import (
    read_systemctl_calls,
    write_fake_systemctl,
)
from agent_tools_fake_systemctl_legacy import _systemctl_response

__all__ = [
    "CODEGRAPH_UNIT",
    "ENGINE_LIVENESS_TIMER",
    "ENGINE_UNIT",
    "ENGINE_USER_SCOPE_MESSAGE",
    "FAKE_SYSTEMCTL_LOG_ENV",
    "FAKE_SYSTEMCTL_RUNTIME_ENV",
    "FAKE_SYSTEMCTL_STATE_ENV",
    "FAKE_SYSTEMCTL_STATE_FILE",
    "FakeEngineModel",
    "FakeSystemctlOptions",
    "FakeSystemctlState",
    "read_systemctl_calls",
    "write_fake_systemctl",
]

_ENGINE_USER_SCOPE_WARNING = (
    "Failed to connect to user scope bus: XDG_RUNTIME_DIR and "
    "DBUS_SESSION_BUS_ADDRESS must identify the managed user's bus"
)
type _EngineResponse = tuple[tuple[str, ...], tuple[str, ...], int]


def _user_manager_environment_is_valid() -> bool:
    """Check the bus variables used by the fake unprivileged manager.

    Returns
    -------
    bool
        Whether the isolated user-manager bus environment is valid.
    """
    runtime_directory = os.environ.get(
        FAKE_SYSTEMCTL_RUNTIME_ENV, f"/run/user/{os.getuid()}"
    )
    return (
        os.environ.get("XDG_RUNTIME_DIR") == runtime_directory
        and os.environ.get("DBUS_SESSION_BUS_ADDRESS")
        == f"unix:path={runtime_directory}/bus"
    )


def _record_invocation(args: list[str]) -> None:
    """Append one argument vector to the configured JSON-lines log."""
    log_path = Path(os.environ[FAKE_SYSTEMCTL_LOG_ENV])
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(args) + "\n")


def _engine_model(raw: dict[str, object]) -> FakeEngineModel | None:
    """Return the configured strict engine model, if any.

    Returns
    -------
    FakeEngineModel | None
        The model, or ``None`` for a legacy run.
    """
    stored = raw.get("engine_model")
    if not isinstance(stored, dict):
        return None
    model = typ.cast("dict[str, object]", stored)
    return FakeEngineModel(
        unit_files=typ.cast("dict[str, str]", model["unit_files"]),
        strict=bool(model.get("strict", True)),
        violations_log=typ.cast("str | None", model.get("violations_log")),
        initial_states=typ.cast(
            "dict[str, dict[str, object]] | None", model.get("initial_states")
        ),
    )


def _persisted_engine_response(
    args: tuple[str, ...],
    raw: dict[str, object],
    state_path: Path,
    model: FakeEngineModel,
) -> _EngineResponse:
    """Answer one engine-model call and persist any transition.

    Returns
    -------
    _EngineResponse
        Stdout lines, stderr lines and exit status.
    """
    before = json.dumps(raw, sort_keys=True)
    response = _engine_response(args, raw, model)
    after = json.dumps(raw, sort_keys=True)
    if after != before:
        state_path.write_text(after, encoding="utf-8")
    return response


_LEGACY_USER_UNITS = frozenset({LODY_UNIT, CODEGRAPH_UNIT})


def _is_legacy_user_call(args: tuple[str, ...], model: FakeEngineModel) -> bool:
    """Return whether *args* is a supported legacy user-scope call.

    Returns
    -------
    bool
        Whether the call targets a reviewed Lody or retired user unit and
        names no engine unit.
    """
    return (
        "--user" in args
        and any(name in _LEGACY_USER_UNITS for name in args)
        and not any(name in model.unit_files for name in args)
    )


def _manager_response(args: tuple[str, ...]) -> _EngineResponse:
    """Return the fake manager's response to one recorded invocation.

    Returns
    -------
    _EngineResponse
        Stdout lines, stderr lines and exit status.
    """
    state_path = Path(os.environ[FAKE_SYSTEMCTL_STATE_ENV])
    raw = json.loads(state_path.read_text(encoding="utf-8"))
    model = _engine_model(raw)
    if model is not None and not _is_legacy_user_call(args, model):
        return _persisted_engine_response(args, raw, state_path, model)
    if "--user" in args and not _user_manager_environment_is_valid():
        return (), (_ENGINE_USER_SCOPE_WARNING,), 1
    return _systemctl_response(args, FakeSystemctlState(**raw))


def _emit(response: _EngineResponse) -> None:
    """Print the response's stdout and stderr lines."""
    stdout, stderr, _status = response
    for line in stdout:
        print(line)
    for line in stderr:
        print(line, file=sys.stderr)


def _run_fake_systemctl() -> int:
    """Record an invocation and emit the fixture-backed manager response.

    Returns
    -------
    int
        Exit status reported to the calling process.
    """
    args = sys.argv[1:]
    _record_invocation(args)
    response = _manager_response(tuple(args))
    _emit(response)
    return response[2]


if __name__ == "__main__":
    raise SystemExit(_run_fake_systemctl())
