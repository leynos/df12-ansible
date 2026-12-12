"""Typed transport shapes and operation outcomes for goose extensions.

These types describe only goose native configuration and module result data.
"""

from __future__ import annotations

import dataclasses
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc


class _CommonExtensionDefinition(typ.TypedDict):
    """Known fields shared by generated extension definitions."""

    name: str
    env_keys: typ.NotRequired[list[str]]
    enabled: typ.NotRequired[bool]
    bundled: typ.NotRequired[bool]
    description: typ.NotRequired[str]
    timeout: typ.NotRequired[int]
    available_tools: typ.NotRequired[list[str]]


class StdioExtensionDefinition(_CommonExtensionDefinition):
    """Generated fields for a stdio extension.

    Attributes
    ----------
    name : str
        Required common extension name.
    env_keys : list[str], optional
        Optional common names of environment variables read from the host.
    enabled : bool, optional
        Optional common flag controlling whether the extension is enabled.
    bundled : bool, optional
        Optional common flag indicating whether the extension is bundled.
    description : str, optional
        Optional common human-readable extension description.
    timeout : int, optional
        Optional common per-extension start-up timeout in seconds.
    available_tools : list[str], optional
        Optional common allow-list of tool names exposed by the extension.
    type : Literal["stdio"]
        Required transport discriminator. This definition is only for stdio
        extensions.
    cmd : str | None
        Required field for a present stdio extension. The generated value is
        nullable in the typed shape, but must be a non-empty executable
        command when the extension is present.
    args : list[str]
        Required stdio command arguments. The module supplies an empty list
        by default; this field is not used by other transports.
    envs : Mapping[str, object]
        Required inline stdio environment mapping. The module supplies an
        empty mapping by default; this field is not used by other transports.
    """

    type: typ.Literal["stdio"]
    cmd: str | None
    args: list[str]
    envs: cabc.Mapping[str, object]


class StreamableHttpExtensionDefinition(_CommonExtensionDefinition):
    """Generated fields for a Streamable HTTP extension.

    Attributes
    ----------
    name : str
        Required common extension name.
    env_keys : list[str], optional
        Optional common names of environment variables read from the host.
    enabled : bool, optional
        Optional common flag controlling whether the extension is enabled.
    bundled : bool, optional
        Optional common flag indicating whether the extension is bundled.
    description : str, optional
        Optional common human-readable extension description.
    timeout : int, optional
        Optional common per-extension start-up timeout in seconds.
    available_tools : list[str], optional
        Optional common allow-list of tool names exposed by the extension.
    type : Literal["streamable_http"]
        Required transport discriminator. This definition is only for
        Streamable HTTP extensions.
    uri : str | None
        Required field for a present Streamable HTTP extension. The generated
        value is nullable in the typed shape, but must be a non-blank endpoint
        URI when the extension is present.
    envs : Mapping[str, object], optional
        Optional inline Streamable HTTP environment mapping. Empty mappings
        are omitted from the generated definition; this field is not emitted
        for other transports.
    headers : dict[str, str], optional
        Optional Streamable HTTP request headers. Keys and values must be
        strings, and empty mappings are omitted. Header values are redacted in
        module results but remain in the managed configuration.
    """

    type: typ.Literal["streamable_http"]
    uri: str | None
    envs: typ.NotRequired[cabc.Mapping[str, object]]
    headers: typ.NotRequired[dict[str, str]]


class BuiltinExtensionDefinition(_CommonExtensionDefinition):
    """Generated fields for a builtin extension.

    Attributes
    ----------
    name : str
        Required common extension name.
    env_keys : list[str], optional
        Optional common names of environment variables read from the host.
    enabled : bool, optional
        Optional common flag controlling whether the extension is enabled.
    bundled : bool, optional
        Optional common flag indicating whether the extension is bundled.
    description : str, optional
        Optional common human-readable extension description.
    timeout : int, optional
        Optional common per-extension start-up timeout in seconds.
    available_tools : list[str], optional
        Optional common allow-list of tool names exposed by the extension.
    type : Literal["builtin"]
        Required transport discriminator. This definition is only for builtin
        extensions.

    Notes
    -----
    Builtin definitions do not generate stdio fields (``cmd``, ``args``, or
    ``envs``) or Streamable HTTP fields (``uri`` or ``headers``). The common
    optional fields above remain available to builtin extensions.
    """

    type: typ.Literal["builtin"]


@dataclasses.dataclass(frozen=True, slots=True)
class ExtensionParams:
    """Value object encapsulating the parameters of one goose extension."""

    name: str
    type: str
    cmd: str | None = None
    args: list[str] = dataclasses.field(default_factory=list)
    envs: cabc.Mapping[str, object] = dataclasses.field(default_factory=dict)
    env_keys: list[str] | None = None
    uri: str | None = None
    headers: dict[str, str] = dataclasses.field(default_factory=dict)
    enabled: bool | None = None
    bundled: bool | None = None
    description: str | None = None
    timeout: int | None = None
    available_tools: list[str] | None = None
    extra: cabc.Mapping[str, object] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True, slots=True)
class ExtensionResult:
    """Immutable outcome of a managed goose extension operation."""

    changed: bool
    existed_before: bool
    path: str
    data: dict[str, typ.Any]
    desired: ExtensionDefinition | None


type ExtensionDefinition = (
    StdioExtensionDefinition
    | StreamableHttpExtensionDefinition
    | BuiltinExtensionDefinition
)


type DynamicExtensionDefinition = dict[str, object]


type ArgumentSpec = dict[str, dict[str, object]]
