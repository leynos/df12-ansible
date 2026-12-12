"""Build goose Open Plugins hook documents.

The goose plugin module owns this utility; reuse it for the same Open Plugins
hook document contract.
"""

from __future__ import annotations

import typing as typ

from . import agent_config_common as _agent_config_common


def _build_hook_action(hook: dict[str, typ.Any]) -> dict[str, typ.Any]:
    """Build a single hook action mapping.

    Returns
    -------
    dict[str, typ.Any]
        The validated command action mapping for one goose hook.

    Raises
    ------
    ValueError
        If the hook has no event or command.
    """
    if not hook.get("event"):
        msg = "each hook requires an 'event'"
        raise ValueError(msg)
    if not hook.get("command"):
        msg = f"each hook requires a 'command' event={hook.get('event')!r}"
        raise ValueError(msg)
    return _agent_config_common.clean_dict({
        "type": hook.get("type") or "command",
        "command": hook["command"],
        "timeout": hook.get("timeout"),
    })


class _HookGroup(typ.TypedDict):
    """Native goose hook actions grouped by optional matcher."""

    hooks: list[dict[str, object]]
    matcher: typ.NotRequired[str]


def _find_hook_group(
    groups: list[_HookGroup], matcher: str | None
) -> _HookGroup | None:
    """Return an existing hook group matching *matcher*, if any.

    Returns
    -------
    _HookGroup | None
        The existing group whose matcher equals the requested matcher, or None if none
        matches.
    """
    for group in groups:
        if group.get("matcher") == matcher:
            return group
    return None


def _append_action_to_event(
    groups: list[_HookGroup],
    matcher: str | None,
    action: dict[str, object],
) -> None:
    """Find or create a hook group for *matcher* and append *action* to it."""
    group: _HookGroup | None = _find_hook_group(groups, matcher)
    if group is None:
        group = {"hooks": []}
        if matcher not in {None, ""}:
            group["matcher"] = matcher
        groups.append(group)
    group["hooks"].append(action)


def build_hooks_document(hooks: list[dict[str, typ.Any]]) -> dict[str, typ.Any]:
    """Build the ``hooks/hooks.json`` document from a list of hook entries.

    Returns
    -------
    dict[str, typ.Any]
        The hooks document grouped by event.
    """
    events: dict[str, list[_HookGroup]] = {}
    for hook in hooks:
        action = _build_hook_action(hook)
        event = hook["event"]
        matcher = hook.get("matcher")
        _append_action_to_event(events.setdefault(event, []), matcher, action)
    return {"hooks": events}
