"""Legacy fixed responses for the fake systemd manager.

These responses predate the fixture-owned engine model. Launcher suites and
role suites that configure no ``engine_model`` still use them, so the strict
model must not change any of their answers.
"""

import os
from pathlib import Path

from agent_tools_fake_systemctl_common import (
    CODEGRAPH_UNIT,
    ENGINE_LIVENESS_TIMER,
    ENGINE_UNIT,
    ENGINE_USER_SCOPE_REFUSAL,
    LODY_UNIT,
    FakeSystemctlState,
)

_LIVENESS_TIMER_PROPERTIES = {
    "LoadState": "loaded",
    "ActiveState": "inactive",
    "UnitFileState": "enabled",
}
CODEGRAPH_SHOW_PREFIX = ("--user", "show", CODEGRAPH_UNIT)
# Ansible's systemd module asks the default manager with a bare ``show``.
ENGINE_SHOW_PREFIXES = (
    ("--system", "show", ENGINE_UNIT),
    ("show", ENGINE_UNIT),
)
ENGINE_LIVENESS_SHOW_PREFIXES = (
    ("--system", "show", ENGINE_LIVENESS_TIMER),
    ("show", ENGINE_LIVENESS_TIMER),
)
SHOW_PREFIXES = (
    CODEGRAPH_SHOW_PREFIX,
    *ENGINE_SHOW_PREFIXES,
    *ENGINE_LIVENESS_SHOW_PREFIXES,
)

_RUNTIME_RESPONSES: dict[str, tuple[tuple[str, ...], tuple[str, ...], int]] = {
    "active": (("active",), (), 0),
    "inactive": (("inactive",), (), 3),
    "unknown": (("inactive",), (), 4),
    "error": (
        (),
        ("Failed to connect to bus: No such file or directory",),
        1,
    ),
}
_LODY_RUNTIME_RESPONSES: dict[str, tuple[tuple[str, ...], tuple[str, ...], int]] = {
    **_RUNTIME_RESPONSES,
    "error": ((), (), 1),
}
_UNIT_FILE_RESPONSES: dict[str | None, tuple[tuple[str, ...], int]] = {
    None: ((), 0),
    "enabled": (("enabled",), 0),
    "disabled": ((), 1),
}


def _task_limit_value(line: str) -> str | None:
    """Return a TasksMax assignment from one unit-file line.

    Returns
    -------
    str | None
        The configured value, or None when the line assigns another setting.
    """
    key, separator, value = line.partition("=")
    if not separator or key.strip() != "TasksMax":
        return None
    return value.strip() or "unset"


def _task_limits_from_file(path: Path) -> tuple[str, ...]:
    """Read the TasksMax assignments from one isolated unit file.

    Returns
    -------
    tuple[str, ...]
        Assignments in file order, or an empty tuple when the file is absent.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return ()
    return tuple(
        task_limit
        for line in lines
        if (task_limit := _task_limit_value(line)) is not None
    )


def _read_task_limit_response() -> tuple[tuple[str, ...], tuple[str, ...], int]:
    """Derive the reported task limit and paths from the isolated unit files.

    Returns
    -------
    tuple[tuple[str, ...], tuple[str, ...], int]
        Fake stdout lines, stderr lines and process exit status.
    """
    home = Path(os.environ["HOME"])
    unit_path = home / f".config/systemd/user/{LODY_UNIT}"
    dropin_directory = unit_path.with_name(unit_path.name + ".d")
    dropins = sorted(dropin_directory.glob("*.conf"))
    task_limits = [
        task_limit
        for path in (unit_path, *dropins)
        for task_limit in _task_limits_from_file(path)
    ]
    task_limit = task_limits[-1] if task_limits else "unset"
    return (
        (f"TasksMax={task_limit}", "DropInPaths=" + " ".join(map(str, dropins))),
        (),
        0,
    )


def _systemctl_response(
    args: tuple[str, ...],
    state: FakeSystemctlState,
) -> tuple[tuple[str, ...], tuple[str, ...], int]:
    """Return the fake response for a requested systemctl command.

    Returns
    -------
    tuple[tuple[str, ...], tuple[str, ...], int]
        Stdout lines, stderr lines and process exit status.
    """
    if "--user" in args and ENGINE_UNIT in args:
        return ENGINE_USER_SCOPE_REFUSAL
    if args == ("--user", "show", LODY_UNIT, "--property=TasksMax,DropInPaths"):
        return _read_task_limit_response()

    unit_file_output, unit_file_status = _UNIT_FILE_RESPONSES[state.unit_file_state]
    codegraph_properties = _codegraph_unit_properties(state)
    show_response = _codegraph_show_response(args, codegraph_properties)
    if show_response is not None:
        return show_response

    lody_active = "active" if state.lody_runtime_state == "active" else "inactive"
    responses = {
        ("--user", "is-active", CODEGRAPH_UNIT): _RUNTIME_RESPONSES[
            state.runtime_state
        ],
        ("is-active", ENGINE_UNIT): _RUNTIME_RESPONSES[state.runtime_state],
        ("--user", "is-active", LODY_UNIT): _LODY_RUNTIME_RESPONSES[
            state.lody_runtime_state
        ],
        ("--user", "show", LODY_UNIT): (
            ("LoadState=loaded", f"ActiveState={lody_active}", "UnitFileState=enabled"),
            (),
            0,
        ),
        ("--user", "is-enabled", CODEGRAPH_UNIT, "-l"): (
            unit_file_output,
            (),
            unit_file_status,
        ),
    }
    return responses.get(args, ((), (), 0))


def _codegraph_unit_properties(state: FakeSystemctlState) -> dict[str, str]:
    """Build the properties exposed for the fake CodeGraph service.

    Returns
    -------
    dict[str, str]
        Properties reported for the isolated service. ``User`` is the
        dedicated engine account; launcher fixtures that substitute another
        engine user override it through ``show_properties``.
    """
    active_state = "active" if state.runtime_state == "active" else "inactive"
    return {
        "LoadState": "loaded",
        "ActiveState": active_state,
        "UnitFileState": "enabled",
        "User": "codegraph",
        "MainPID": "0",
        "ControlGroup": "/",
        **(state.show_properties or {}),
    }


def _codegraph_show_response(
    args: tuple[str, ...],
    properties: dict[str, str],
) -> tuple[tuple[str, ...], tuple[str, ...], int] | None:
    """Return a CodeGraph ``show`` response, or ``None`` for another command.

    Returns
    -------
    tuple[tuple[str, ...], tuple[str, ...], int] | None
        Fake stdout, stderr, and exit status; ``None`` for another command.
    """
    prefix = next(
        (
            candidate
            for candidate in SHOW_PREFIXES
            if args[: len(candidate)] == candidate
        ),
        None,
    )
    if prefix is None:
        return None
    is_timer = prefix in ENGINE_LIVENESS_SHOW_PREFIXES
    unit_properties = _LIVENESS_TIMER_PROPERTIES if is_timer else properties
    if len(args) == len(prefix):
        names = tuple(unit_properties)
    elif len(args) == len(prefix) + 1 and args[-1].startswith("--property="):
        names = tuple(args[-1].partition("=")[2].split(","))
    else:
        return None
    rendered = tuple(
        f"{name}={unit_properties[name]}" for name in names if name in unit_properties
    )
    return rendered, (), 0
