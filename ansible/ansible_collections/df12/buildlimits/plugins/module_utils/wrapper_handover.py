# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Plan the handover of compiler-wrapper settings, and their restoration.

Compile admission takes over settings such as Cargo's ``build.rustc-wrapper``
and an agent's ``RUSTC_WRAPPER`` environment entry. Those settings usually
hold a value some other tool wrote, and disabling admission must put that
value back. This module decides what to change and what the record of each
setting's earlier value must say; :mod:`wrapper_files` reads the settings and
stores the record. Nothing here writes a configuration file, so callers apply
the planned changes with their existing structured TOML and JSON modules.

The planning functions are pure: they take the settings' current values and
the record, and return the new record and the changes to apply.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

RECORD_VERSION = 1
FORMATS = ("toml", "json")


class HandoverError(Exception):
    """A setting cannot be handed over or read safely."""


@dc.dataclass(frozen=True, slots=True)
class Setting:
    r"""One managed key and the value admission wants in it.

    Attributes
    ----------
    path : str
        The configuration file, with ``~`` expanded.
    format : str
        ``toml`` or ``json``.
    key : str
        A dot-separated key path; ``\\.`` is a literal dot.
    value : str
        The value to install.
    replaceable : tuple[str, ...]
        Earlier values that may be replaced. Any other earlier value is an
        unknown wrapper, which the handover refuses to drop.
    """

    path: str
    format: str
    key: str
    value: str
    replaceable: tuple[str, ...] = ()

    @property
    def address(self) -> tuple[str, str]:
        """Identify the setting's file and key.

        Returns
        -------
        tuple[str, str]
            The path and key.
        """
        return self.path, self.key


@dc.dataclass(frozen=True, slots=True)
class Entry:
    """A recorded setting: its value before the takeover and the one installed.

    Attributes
    ----------
    path : str
        The configuration file.
    format : str
        ``toml`` or ``json``.
    key : str
        The key path.
    prior : str | None
        The value before the first takeover, or ``None`` when it was absent.
    managed : str
        The value the takeover installed.
    """

    path: str
    format: str
    key: str
    prior: str | None
    managed: str

    @property
    def address(self) -> tuple[str, str]:
        """Identify the entry's file and key.

        Returns
        -------
        tuple[str, str]
            The path and key.
        """
        return self.path, self.key


@dc.dataclass(frozen=True, slots=True)
class Change:
    """One edit for the caller to apply with a structured-file module.

    Attributes
    ----------
    path : str
        The configuration file.
    format : str
        ``toml`` or ``json``.
    key : str
        The key path.
    state : str
        ``present`` to set ``value``, ``absent`` to remove the key.
    value : str | None
        The value to set, when ``state`` is ``present``.
    """

    path: str
    format: str
    key: str
    state: str
    value: str | None = None


type Current = cabc.Mapping[tuple[str, str], str | None]


def plan_takeover(
    settings: cabc.Sequence[Setting],
    current: Current,
    record: cabc.Sequence[Entry],
    converted: cabc.Set[tuple[str, str]] = frozenset(),
) -> tuple[list[Entry], list[Change], list[str], bool]:
    """Plan installing the managed values, recording prior values first.

    Parameters
    ----------
    settings : Sequence[Setting]
        The settings to take over.
    current : Mapping[tuple[str, str], str | None]
        Each setting's current value, by path and key; ``None`` when absent.
    record : Sequence[Entry]
        The existing record.
    converted : Set[tuple[str, str]]
        Addresses that hold a converted copy of the text last written. An
        omitted setting among them stays recorded until a run finds it repaired.

    Returns
    -------
    tuple[list[Entry], list[Change], list[str], bool]
        The new record, changes to apply, warnings, and whether retirement is
        complete.

    Raises
    ------
    HandoverError
        If any setting holds an unknown value; nothing is planned then.

    Examples
    --------
    >>> setting = Setting("/c.toml", "toml", "build.rustc-wrapper", "/adapter",
    ...                   replaceable=("/notdeadyet",))
    >>> entries, changes, warnings, complete = plan_takeover(
    ...     [setting], {setting.address: "/notdeadyet"}, [])
    >>> entries[0].prior, changes[0].value
    ('/notdeadyet', '/adapter')
    >>> warnings, complete
    ([], True)
    """
    recorded = {entry.address: entry for entry in record}
    error = _unknown_supplied(settings, current, recorded)
    if error:
        raise HandoverError(error)
    entries, retirement_changes, warnings, retired = _retire_omitted(
        settings, current, record, converted
    )

    changes = []
    for setting in settings:
        value = current[setting.address]
        earlier = recorded.get(setting.address)
        prior = earlier.prior if earlier is not None else value
        entries[setting.address] = Entry(
            setting.path, setting.format, setting.key, prior, setting.value
        )
        if value != setting.value:
            changes.append(
                Change(
                    setting.path, setting.format, setting.key, "present", setting.value
                )
            )
    changes.extend(retirement_changes)
    return list(entries.values()), changes, warnings, retired


def _unknown_supplied(
    settings: cabc.Sequence[Setting],
    current: Current,
    recorded: dict[tuple[str, str], Entry],
) -> str | None:
    """Return an error when supplied settings contain unknown values.

    Returns
    -------
    str | None
        The rejection message, or ``None`` when every supplied value is safe.
    """
    unknown = [
        f"{setting.key} in {setting.path} holds {current[setting.address]!r}"
        for setting in settings
        if not _may_replace(setting, current[setting.address], recorded)
    ]
    if unknown:
        return "refusing to replace unknown compiler wrappers: " + "; ".join(unknown)
    return None


def _retire_omitted(
    settings: cabc.Sequence[Setting],
    current: Current,
    record: cabc.Sequence[Entry],
    converted: cabc.Set[tuple[str, str]],
) -> tuple[dict[tuple[str, str], Entry], list[Change], list[str], bool]:
    """Restore recorded settings whose addresses are no longer supplied.

    Returns
    -------
    tuple[dict[tuple[str, str], Entry], list[Change], list[str], bool]
        The pending record, edits to apply, warnings for operator changes, and
        whether no omitted setting is still waiting for an edit or a repair.
    """
    supplied_addresses = {setting.address for setting in settings}
    omitted = [entry for entry in record if entry.address not in supplied_addresses]
    retirement_changes, warnings = plan_restore(omitted, current)
    pending_addresses = {(change.path, change.key) for change in retirement_changes}
    unrepaired = {entry.address for entry in omitted} & converted
    entries = {entry.address: entry for entry in record}
    for entry in omitted:
        if entry.address not in pending_addresses | unrepaired:
            entries.pop(entry.address, None)
    retired = not (retirement_changes or unrepaired)
    return entries, retirement_changes, warnings, retired


def plan_restore(
    record: cabc.Sequence[Entry], current: Current
) -> tuple[list[Change], list[str]]:
    """Plan putting back every recorded prior value still displaced.

    A setting that no longer holds the managed value was changed by someone
    else since the takeover, so it is left alone and reported.

    Parameters
    ----------
    record : Sequence[Entry]
        The record of the takeover.
    current : Mapping[tuple[str, str], str | None]
        Each recorded setting's current value.

    Returns
    -------
    tuple[list[Change], list[str]]
        The changes to apply and warnings about settings left alone. No
        changes means the restoration is complete and the record can go.

    Examples
    --------
    >>> entry = Entry("/c.toml", "toml", "build.rustdoc", None, "/adapter")
    >>> plan_restore([entry], {entry.address: "/adapter"})[0][0].state
    'absent'
    """
    changes = []
    warnings = []
    for entry in record:
        value = current[entry.address]
        if value == entry.prior:
            continue
        if value != entry.managed:
            warnings.append(
                f"{entry.key} in {entry.path} was changed to {value!r} after the "
                "takeover and is left as it is"
            )
            continue
        if entry.prior is None:
            changes.append(Change(entry.path, entry.format, entry.key, "absent"))
        else:
            changes.append(
                Change(entry.path, entry.format, entry.key, "present", entry.prior)
            )
    return changes, warnings


def plan_rewrites(
    record: cabc.Sequence[Entry],
    converted: cabc.Set[tuple[str, str]],
    changes: cabc.Sequence[Change],
) -> list[Change]:
    """Plan writing back as text the values a file holds as another type.

    Parameters
    ----------
    record : Sequence[Entry]
        The record of the takeover.
    converted : Set[tuple[str, str]]
        Addresses that hold a converted copy of the text last written.
    changes : Sequence[Change]
        The edits already planned, which take precedence.

    Returns
    -------
    list[Change]
        One rewrite of the recorded text for each address not otherwise edited.

    Examples
    --------
    >>> entry = Entry("/s.json", "json", "env.FLAG", None, "True")
    >>> plan_rewrites([entry], {entry.address}, [])[0].value
    'True'
    """
    planned = {(change.path, change.key) for change in changes}
    return [
        Change(entry.path, entry.format, entry.key, "present", entry.managed)
        for entry in record
        if entry.address in converted - planned
    ]


def _may_replace(
    setting: Setting, value: str | None, recorded: dict[tuple[str, str], Entry]
) -> bool:
    """Decide whether a setting's current value may be replaced.

    Returns
    -------
    bool
        Whether the value is absent, already managed, or known replaceable.
    """
    earlier = recorded.get(setting.address)
    known = {setting.value, *setting.replaceable}
    if earlier is not None:
        known.add(earlier.managed)
    return value is None or value in known
