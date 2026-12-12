"""Strict CodeGraph engine model for the fake systemd manager.

The engine model answers the commands the CodeGraph role and its tests issue
against the dedicated system unit. Presence comes from fixture files,
lifecycle transitions persist, observations never rewrite state, and commands
outside the modelled set are recorded and refused. The fake executable imports
this module by name from ``fake-bin``.
"""

import dataclasses
import json
import typing as typ
from pathlib import Path

from agent_tools_fake_systemctl_common import ENGINE_UNIT, FakeEngineModel

_ENGINE_ALLOWED_COMMANDS = frozenset({"--version", "daemon-reload"})
_ENGINE_LIFECYCLE_COMMANDS = frozenset({
    "enable",
    "disable",
    "start",
    "stop",
    "restart",
})
_ENGINE_FLAG_OPTIONS = frozenset({
    "-l",
    "-q",
    "--full",
    "--no-block",
    "--no-legend",
    "--no-pager",
    "--quiet",
})
_ENGINE_VALUE_OPTIONS = frozenset({"-p", "--property"})
type _EngineResponse = tuple[tuple[str, ...], tuple[str, ...], int]


@dataclasses.dataclass(frozen=True, slots=True)
class _EngineCall:
    """One parsed systemctl call against the fixture engine model.

    Parameters
    ----------
    args : tuple[str, ...]
        The invocation's full argument vector.
    model : FakeEngineModel
        The fixture model answering the call.
    unit : str | None
        The single modelled unit named by the call, or ``None`` when it names
        none or any unmodelled target.
    present : bool
        Whether that unit's fixture file exists.
    properties : tuple[str, ...]
        Property names the call requested, or an empty tuple for all.
    """

    args: tuple[str, ...]
    model: FakeEngineModel
    unit: str | None
    present: bool
    properties: tuple[str, ...] = ()


def _engine_violation(
    args: tuple[str, ...],
    model: FakeEngineModel,
    reason: str,
) -> _EngineResponse:
    """Record and refuse one command the strict model does not allow.

    Returns
    -------
    _EngineResponse
        The refusal's stdout, stderr and exit status.
    """
    if model.violations_log:
        log_path = Path(model.violations_log)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"argv": list(args), "reason": reason}) + "\n")
    return (), (reason,), 1


def _engine_unmodelled(call: _EngineCall) -> _EngineResponse:
    """Return the response for a command the model does not define.

    Returns
    -------
    _EngineResponse
        A refusal in strict mode, or a silent success otherwise.
    """
    if not call.model.strict:
        return (), (), 0
    reason = f"unmodelled engine command: {' '.join(call.args)}"
    return _engine_violation(call.args, call.model, reason)


def _engine_unit_defaults(
    model: FakeEngineModel,
    unit: str,
    *,
    present: bool,
) -> dict[str, object]:
    """Return the effective defaults for *unit* without persisting them.

    Returns
    -------
    dict[str, object]
        The configured or presence-derived ``runtime`` and ``enabled`` values.
    """
    if not present:
        return {"runtime": "inactive", "enabled": False}
    configured = (model.initial_states or {}).get(unit, {})
    return {
        "runtime": configured.get(
            "runtime", "active" if unit == ENGINE_UNIT else "inactive"
        ),
        "enabled": bool(configured.get("enabled", True)),
    }


def _engine_unit_view(
    raw: dict[str, object],
    model: FakeEngineModel,
    unit: str,
    *,
    present: bool,
) -> dict[str, object]:
    """Return the effective state without changing the persisted document.

    Returns
    -------
    dict[str, object]
        The stored state when one exists, otherwise the effective defaults.
    """
    if not present:
        return _engine_unit_defaults(model, unit, present=False)
    units = raw.get("engine_units")
    stored = units.get(unit) if isinstance(units, dict) else None
    if isinstance(stored, dict):
        return typ.cast("dict[str, object]", stored)
    return _engine_unit_defaults(model, unit, present=True)


def _engine_transition_state(
    raw: dict[str, object],
    model: FakeEngineModel,
    unit: str,
    *,
    present: bool,
) -> dict[str, object]:
    """Return the mutable state for one accepted lifecycle transition.

    Returns
    -------
    dict[str, object]
        The persisted ``runtime`` and ``enabled`` values for the unit.
    """
    if raw.get("engine_units") is None:
        raw["engine_units"] = {}
    units = typ.cast("dict[str, dict[str, object]]", raw["engine_units"])
    return units.setdefault(unit, _engine_unit_defaults(model, unit, present=present))


def _engine_show_lines(
    *,
    present: bool,
    enabled: bool,
    runtime: str,
    properties: tuple[str, ...] = (),
) -> tuple[str, ...]:
    """Render the properties Ansible's systemd module reads from ``show``.

    Returns
    -------
    tuple[str, ...]
        The requested ``key=value`` lines, or every modelled property.
    """
    rendered = (
        {
            "LoadState": "not-found",
            "ActiveState": "inactive",
            "UnitFileState": "disabled",
        }
        if not present
        else {
            "LoadState": "loaded",
            "ActiveState": runtime,
            "UnitFileState": "enabled" if enabled else "disabled",
        }
    )
    names = properties or tuple(rendered)
    return tuple(f"{name}={rendered[name]}" for name in names if name in rendered)


def _engine_lifecycle(
    call: _EngineCall,
    command: str,
    raw: dict[str, object],
) -> _EngineResponse | None:
    """Apply a lifecycle command to the persisted unit state.

    Returns
    -------
    _EngineResponse | None
        The response, or ``None`` when *command* is not a lifecycle command.
    """
    if command not in _ENGINE_LIFECYCLE_COMMANDS:
        return None
    if not call.present and call.model.strict:
        reason = f"refused {command} for absent unit {call.unit}"
        return _engine_violation(call.args, call.model, reason)
    unit = typ.cast("str", call.unit)
    state = _engine_transition_state(raw, call.model, unit, present=call.present)
    match command:
        case "enable":
            state["enabled"] = True
        case "disable":
            state["enabled"] = False
        case "start" | "restart":
            state["runtime"] = "active"
        case _:
            state["runtime"] = "inactive"
    return (), (), 0


def _engine_observation(
    call: _EngineCall,
    command: str,
    raw: dict[str, object],
) -> _EngineResponse | None:
    """Answer a read-only lifecycle observation without writing state.

    Returns
    -------
    _EngineResponse | None
        The response, or ``None`` when *command* is not an observation.
    """
    unit = typ.cast("str", call.unit)
    state = _engine_unit_view(raw, call.model, unit, present=call.present)
    enabled = bool(state["enabled"])
    runtime = str(state["runtime"])
    match command:
        case "show":
            lines = _engine_show_lines(
                present=call.present,
                enabled=enabled,
                runtime=runtime,
                properties=call.properties,
            )
            return lines, (), 0
        case "is-enabled":
            if not call.present:
                reason = (
                    f"Failed to get unit file state for {call.unit}: "
                    "No such file or directory"
                )
                return (), (reason,), 1
            return (
                ("enabled" if enabled else "disabled",),
                (),
                0 if enabled else 1,
            )
        case "is-active":
            if not call.present:
                return (("inactive",), (), 4)
            return ((runtime,), (), 0 if runtime == "active" else 3)
        case _:
            return None


def _engine_arguments(
    tokens: tuple[str, ...],
) -> tuple[list[str], tuple[str, ...]] | None:
    """Return requested units and properties, or ``None`` for a bad option.

    Returns
    -------
    tuple[list[str], tuple[str, ...]] | None
        The units and property names, or ``None`` when an option is
        unmodelled.
    """
    units: list[str] = []
    properties: list[str] = []
    index = 0
    while index < len(tokens):
        index = _consume_argument(tokens, index, units, properties)
        if index < 0:
            return None
    return units, tuple(properties)


def _consume_argument(
    tokens: tuple[str, ...],
    index: int,
    units: list[str],
    properties: list[str],
) -> int:
    """Consume one argument into *units* or *properties*.

    Returns
    -------
    int
        The next index, or ``-1`` for an unmodelled option.
    """
    argument = tokens[index]
    if argument in _ENGINE_VALUE_OPTIONS:
        if index + 1 >= len(tokens):
            return -1
        properties.extend(_split_properties(tokens[index + 1]))
        return index + 2
    attached = _attached_properties(argument)
    if attached is not None:
        properties.extend(attached)
        return index + 1
    if argument in _ENGINE_FLAG_OPTIONS:
        return index + 1
    if argument.startswith("-"):
        return -1
    units.append(argument)
    return index + 1


def _attached_properties(argument: str) -> list[str] | None:
    """Return property names attached to *argument*, or ``None``.

    Returns
    -------
    list[str] | None
        The names when the argument is an attached property option.
    """
    if argument.startswith("--property="):
        return _split_properties(argument.partition("=")[2])
    if argument.startswith("-p") and argument != "-p":
        return _split_properties(argument[2:])
    return None


def _split_properties(value: str) -> list[str]:
    """Return the non-empty property names in one comma-separated value.

    Returns
    -------
    list[str]
        The requested property names.
    """
    return [name for name in value.split(",") if name]


def _engine_response(
    args: tuple[str, ...], raw: dict[str, object], model: FakeEngineModel
) -> _EngineResponse:
    """Answer one systemctl call from the fixture-owned engine model.

    Returns
    -------
    _EngineResponse
        The fake manager's stdout, stderr and exit status.
    """
    if "--user" in args:
        message = f"refused --user in engine mode: {' '.join(args)}"
        return _engine_violation(args, model, message)
    scoped = args[1:] if args[:1] == ("--system",) else args
    command = scoped[0] if scoped else ""
    if command in _ENGINE_ALLOWED_COMMANDS and len(scoped) == 1:
        return (), (), 0
    arguments = _engine_arguments(scoped[1:])
    requested, properties = arguments if arguments is not None else ([], ())
    unit = (
        requested[0]
        if len(requested) == 1 and requested[0] in model.unit_files
        else None
    )
    call = _EngineCall(
        args=args,
        model=model,
        unit=unit,
        present=unit is not None and Path(model.unit_files[unit]).exists(),
        properties=properties,
    )
    if unit is None:
        return _engine_unmodelled(call)
    response = _engine_lifecycle(call, command, raw) or _engine_observation(
        call, command, raw
    )
    return response if response is not None else _engine_unmodelled(call)
