"""Assertions shared by the resource validators.

A resource module raises ``ValueError`` for every rule it breaks and lets the
module boundary report it through ``fail_json``, so a validation failure and a
resolution failure reach the operator the same way. The rules live with the
resource that owns them; what is shared is how a broken rule is *said*.

One thing is said often enough to belong here. A parameter that is required
only for one branch of a decision -- a transport, an extension type -- was
written out eight times across four modules, each restating the same
``<field> is required when <selector>=<value>`` sentence and the same
``name=… scope=…`` addressing tail. That is one sentence with placeholders, so
the sentence is written once and the callers supply the particulars.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ansible.module_utils.basic import AnsibleModule

    from .config_types import (
        ConfigModule,
        ConfigurationValue,
        TomlMapping,
    )


@dc.dataclass(frozen=True, slots=True)
class RootMappingLocation:
    """Which document and root to guard, and how to name each in a refusal.

    The root key and the path are plain strings transmitted together, so a
    call site passing them positionally could transpose the key with the path;
    each format also reaches the guard with its own pair of nouns. Grouping
    them lets the manager name them once, as ``NamedEntryLocation`` does for
    the publication that follows.

    Attributes
    ----------
    root_key : str
        Top-level key the named entries live under.
    path : str
        Path the document was read from, named in the failure messages.
    document_noun : str
        Noun for the whole document, such as ``YAML mapping``.
    root_noun : str
        Noun for the root entry, such as ``table``.
    """

    root_key: str
    path: str
    document_noun: str
    root_noun: str


def require_when(
    params: cabc.Mapping[str, typ.Any],
    *,
    field: str,
    selector: str,
    value: str,
) -> None:
    """Raise unless ``field`` is present on the ``selector=value`` branch.

    The addressing tail is appended so a failure names which resource the play
    was managing. A play may create several resources in one task list, and
    ``command is required when transport=stdio`` alone would not say which one
    was refused.

    Parameters
    ----------
    params : Mapping[str, Any]
        Module parameters supplying the field and the addressing.
    field : str
        Parameter required on this branch.
    selector : str
        Parameter whose value selects the branch.
    value : str
        Value of ``selector`` for which ``field`` is required.

    Raises
    ------
    ValueError
        If ``params[field]`` is absent or empty.

    Examples
    --------
    >>> require_when({"transport": "stdio", "command": "mcp"}, field="command",
    ...              selector="transport", value="stdio")
    """
    if not params.get(field):
        msg = (
            f"{field} is required when {selector}={value} "
            f"name={params.get('name')!r} scope={params.get('scope')!r}"
        )
        raise ValueError(msg)


def require_present[BuildT](
    module: AnsibleModule,
    *,
    build: cabc.Callable[[], BuildT],
) -> BuildT | None:
    """Return ``build()`` for ``state=present``, or ``None`` for any other state.

    Three resource modules wanting a public definition open with the same
    three steps: an absent run has nothing to build, a present run validates
    what Ansible cannot before assembling anything, and a rule the resource
    broke comes back as a ``ValueError`` the module boundary reports. Written
    out per module the steps were nine lines each, of which the only line that
    differed was the assembly itself.

    The state gate is the part worth naming: it decides whether validation
    runs at all, so a module that inverted it would validate an absent
    resource and skip a present one.

    ``build`` is deferred rather than passed as a value so an absent run never
    assembles a definition it will discard, and so a builder that validates
    and assembles does both inside the one call.

    Parameters
    ----------
    module : AnsibleModule
        Module whose ``params`` supply ``state`` and that reports a broken
        rule through ``fail_json``.
    build : Callable[[], BuildT]
        The validation and assembly to run for the present state.

    Returns
    -------
    BuildT or None
        Whatever ``build`` returned, or ``None`` when the resource is absent.
        A ``ValueError`` from ``build`` does not return; it ends the run
        through ``module.fail_json``.

    Examples
    --------
    >>> import types
    >>> absent = types.SimpleNamespace(params={"state": "absent"})
    >>> require_present(absent, build=lambda: {"n": 1}) is None
    True
    >>> present = types.SimpleNamespace(params={"state": "present"})
    >>> require_present(present, build=lambda: {"n": 1})
    {'n': 1}
    """
    if module.params["state"] != "present":
        return None
    try:
        return build()
    except ValueError as exc:
        return module.fail_json(msg=str(exc))


def validate_root_mapping(
    module: ConfigModule,
    data: ConfigurationValue | TomlMapping,
    location: RootMappingLocation,
) -> tuple[dict[str, typ.Any], dict[str, typ.Any] | None, bool]:
    """Validate a document's named root mapping without changing the document.

    JSON, YAML, and TOML named-entry management all load the document, refuse
    one that is not a mapping, then look up the root key the entries live
    under. The two refusals are the same decision stated against a different
    format, so the caller names that format in ``RootMappingLocation`` --
    ``JSON object``, ``YAML mapping``, ``TOML root object`` -- and keeps
    ownership of its own format's wording.

    The validated document comes back alongside an existing root because this
    function is what establishes that it *is* a mapping. The loaders are honest
    that a file may hold a scalar, so the caller's own document is only a
    ``ConfigurationValue`` until this check narrows it; returning the narrowed
    value carries that proof to the writer instead of restating it as a cast
    at each call site. A missing root is returned as ``None``. The command
    applying a present-state mutation decides whether and when to create it.

    TOML is overloaded separately because its value type admits ``date``,
    ``time`` and ``datetime`` scalars that the JSON and YAML alias excludes,
    so a TOML mapping is not one of that alias's members.

    Parameters
    ----------
    module : ConfigModule
        Module used for failure reporting.
    data : ConfigurationValue or TomlMapping
        Document just loaded from ``path``.
    location : RootMappingLocation
        Root key, path, and the two nouns the refusals should use.

    Returns
    -------
    tuple[ConfigurationMapping, ConfigurationMapping or None, bool] or
    tuple[TomlMapping, TomlMapping or None, bool]
        The validated document, its existing named root mapping (or ``None``),
        and whether ``root_key`` was present.
    """
    if not isinstance(data, dict):
        module.fail_json(msg=f"Expected {location.document_noun} in {location.path}")
    root_existed = location.root_key in data
    if not root_existed:
        return data, None, False
    root = data[location.root_key]
    if not isinstance(root, dict):
        msg = (
            f"Expected '{location.root_key}' to be a "
            f"{location.root_noun} in {location.path}"
        )
        module.fail_json(msg=msg)
    return data, root, root_existed
