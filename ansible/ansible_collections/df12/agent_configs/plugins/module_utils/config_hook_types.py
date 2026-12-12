"""Typed selections and mutation context for JSON hook configuration."""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .config_types import ConfigurationMapping


class GetHookListOptions(typ.TypedDict):
    """Related options for get hook list.

    Attributes
    ----------
    create : bool
        Create a missing hooks list when true; otherwise treat it as empty.
    """

    create: bool


class UpsertHookJsonGroupOptions(typ.TypedDict):
    """Related options for upsert hook json group.

    Attributes
    ----------
    desired_hook : ConfigurationMapping
        Hook mapping to insert or replace.
    identity_keys : Iterable[str]
        Fields that identify an existing hook.
    event : str
        Hook event being managed.
    path : str
        Config path used in validation errors.
    """

    desired_hook: ConfigurationMapping
    identity_keys: cabc.Iterable[str]
    event: str
    path: str


class RemoveHookJsonGroupOptions(typ.TypedDict):
    """Related options for remove hook json group.

    Attributes
    ----------
    identity_keys : Iterable[str]
        Fields that identify the hook to remove.
    event : str
        Hook event being managed.
    path : str
        Config path used in validation errors.
    """

    identity_keys: cabc.Iterable[str]
    event: str
    path: str


class ManageHookJsonOptions(typ.TypedDict):
    """Related options for manage hook json.

    Attributes
    ----------
    desired_hook : ConfigurationMapping
        Hook mapping to insert, replace, or remove.
    state : str
        Selects present or absent state.
    identity_keys : Iterable[str]
        Fields that define hook identity within its group.
    """

    desired_hook: ConfigurationMapping
    state: str
    identity_keys: cabc.Iterable[str]


class HookListSelectionOptions(GetHookListOptions):
    """Combine the resource selection with its existing mutation options.

    Attributes
    ----------
    event : str
        Selected resource content or identity, alongside the inherited options.
    """

    event: str


class HookUpsertSelectionOptions(UpsertHookJsonGroupOptions):
    """Combine the resource selection with its existing mutation options.

    Attributes
    ----------
    matcher : str | None
        Selected resource content or identity, alongside the inherited options.
    """

    matcher: str | None


class HookRemovalSelectionOptions(RemoveHookJsonGroupOptions):
    """Combine the resource selection with its existing mutation options.

    Attributes
    ----------
    desired_hook : ConfigurationMapping
        Selected resource content or identity, alongside the inherited options.
    """

    desired_hook: ConfigurationMapping


class HookJsonSelectionOptions(ManageHookJsonOptions):
    """Combine the resource selection with its existing mutation options.

    Attributes
    ----------
    matcher : str | None
        Selected resource content or identity, alongside the inherited options.
    """

    matcher: str | None


class HookMutationOptions(HookJsonSelectionOptions):
    """Hook selection with its validation and logging context.

    Attributes
    ----------
    event : str
        Event containing the selected matcher group.
    path : str
        Configuration path used for validation failures.
    """

    event: str
    path: str
