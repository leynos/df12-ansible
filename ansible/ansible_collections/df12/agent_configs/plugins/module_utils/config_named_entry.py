"""Publish one named-entry mutation with shared check-mode handling.

The JSON and YAML managers both address a single named entry inside a
document, and both end the same way once their mutator reports a change: in
check mode they log what they would have written and return without touching
the file, and otherwise they write the file and log for real. The addressed
entry and the pending publication travel together as the two dataclasses
here, so a call site cannot transpose the file with the root key or the entry
with the state.

This contract lives apart from :mod:`config_io` because it is about reporting
a mutation, not about reading and writing files: the format's own writer is
supplied by the caller, and this module never opens a path itself.
"""

from __future__ import annotations

import dataclasses
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .config_types import ConfigModule

from .config_io import log_operation


@dataclasses.dataclass(frozen=True, slots=True)
class NamedEntryLocation:
    """The five strings naming one named entry and its log operation.

    The file, the root key, the entry name, the requested state and the
    operation identifier are transmitted together: they are what the caller
    addresses, and all five are plain strings, so a call site passing them
    positionally could transpose the file with the root key or the entry with
    the state without the type checker objecting. Grouping them means the
    manager names them once.

    Attributes
    ----------
    path : str
        File being managed.
    root_key : str
        Root key the entry lives under.
    name : str
        Entry being managed within the root key.
    state : str
        Requested present or absent state.
    operation : str
        Stable operation identifier the caller logs under, such as
        ``manage_named_json_entry``.
    """

    path: str
    root_key: str
    name: str
    state: str
    operation: str

    def logged_fields(self) -> dict[str, str]:
        """Return the location fields the log payload records.

        Returns
        -------
        dict[str, str]
            The file, root key, entry name and state, under their log names.
        """
        return {
            "path": self.path,
            "root_key": self.root_key,
            "name": self.name,
            "state": self.state,
        }


@dataclasses.dataclass(frozen=True, slots=True)
class NamedEntryPublication[DataT]:
    """A named-entry mutation awaiting publication, with its format's writer.

    The change status, the writer that would store the document and the
    document itself all describe one pending write. ``writer`` is the format's
    change-detecting writer rather than a bare file write, so the format stays
    with the module that owns it while the document travels with the mutation
    that produced it.

    The document is a type parameter because each format writes its own
    mapping without mutating it further: the writer's data parameter and the
    caller's own document are the same ``DataT``, so a JSON document cannot be
    handed to the YAML writer by mistake.

    Attributes
    ----------
    changed : bool
        Whether the caller's mutator changed the entry.
    writer : Callable[[ConfigModule, str, DataT], bool]
        The format's change-detecting writer, applied only on a real change
        outside check mode. It always returns a ``bool``; the shared manager
        reports the caller's ``changed`` instead.
    data : DataT
        The document to write when the change is applied.
    """

    changed: bool
    writer: cabc.Callable[[ConfigModule, str, DataT], bool]
    data: DataT


def persist_named_entry[DataT](
    module: ConfigModule,
    entry: NamedEntryLocation,
    publication: NamedEntryPublication[DataT],
) -> bool:
    """Persist a changed named entry, reporting a check-mode run without writing.

    Every named-entry manager ends the same way once its mutator has reported a
    change: in check mode it logs the change it would have made and returns
    without touching the file, and otherwise it writes the file and logs for
    real. The two structured formats each wrote that sequence out, so a fix to
    the payload or the check-mode guard had to be made twice.

    A change of ``False`` writes nothing and is still logged, so callers pass
    the ``changed`` their own mutator reported rather than pre-filtering it.

    Parameters
    ----------
    module : ConfigModule
        Module providing the check-mode flag, logging boundary, and writer.
    entry : NamedEntryLocation
        The addressed entry and the operation identifier to log it under.
    publication : NamedEntryPublication
        The mutation to publish, its format's writer, and the document.

    Returns
    -------
    bool
        ``publication.changed``, unchanged, so callers can return the pair
        directly.
    """
    fields = entry.logged_fields()
    if publication.changed and module.check_mode:
        log_operation(module, entry.operation, **fields, changed=True, check_mode=True)
        return True
    if publication.changed:
        publication.writer(module, entry.path, publication.data)
    log_operation(module, entry.operation, **fields, changed=publication.changed)
    return publication.changed
