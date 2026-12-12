r"""Construct and interpret one batched ``git check-attr -z`` exchange.

``git_attributes`` validates and groups requests; this module turns a group into
an argument vector with its paths on standard input, parses Git's records
strictly, and correlates every result with the request that asked for it. A
malformed or truncated answer raises
``git_attributes.GitAttributeError`` rather than degrading to ``unspecified``.
``git_attribute_process`` owns the process itself: the environment it runs
under, the timing span and the launch-failure message. This module never
touches the environment and never starts a process.

Only ``git_attribute_info`` and its tests use these helpers.
"""

from __future__ import annotations

import dataclasses as dc
import os
import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    git_attributes,
)

from .git_attributes import ERROR_PREFIX

if typ.TYPE_CHECKING:
    import collections.abc as cabc

NAMED_STATES = frozenset({"set", "unset", "unspecified"})


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class AttributeObservation:
    """One requested path and attribute result with its request identity.

    Attributes
    ----------
    query_id : str
        Identity of the query that requested this result.
    repository : str
        Repository work tree passed to ``git -C``.
    path : str
        Requested path relative to *repository*.
    attribute : str
        Requested Git attribute name.
    state : str
        ``set``, ``unset``, ``unspecified`` or ``value``. Git prints the same
        field for ``-merge`` and ``merge=unset``, so the module reports both
        as ``unset`` and cannot distinguish them.
    value : str
        Git's raw protocol value; equal to *state* for the three named states
        and the assigned string for ``value``.
    """

    query_id: str
    repository: str
    path: str
    attribute: str
    state: str
    value: str

    def as_result(self) -> dict[str, str]:
        """Return the Ansible result mapping for this observation.

        Returns
        -------
        dict[str, str]
            Stable request identity, repository, path, attribute, named state
            and Git's raw value field.
        """
        return {
            "query": self.query_id,
            "repository": self.repository,
            "path": self.path,
            "attribute": self.attribute,
            "state": self.state,
            "value": self.value,
        }


def build_argv(
    git_executable: str, group: git_attributes.AttributeGroup
) -> tuple[str, ...]:
    """Return the argument vector for one group's Git query.

    Paths travel on standard input through ``--stdin`` rather than in the
    vector, so a batch larger than the operating system's argument limit still
    runs. ``stdin_payload`` supplies the matching path list.

    Parameters
    ----------
    git_executable : str
        Resolved Git executable on the managed host.
    group : git_attributes.AttributeGroup
        Group whose repository and attributes are queried.

    Returns
    -------
    tuple[str, ...]
        Argument vector passed to the process boundary without a shell.
    """
    return (
        git_executable,
        "-C",
        group.repository,
        "check-attr",
        "--stdin",
        "-z",
        *group.attributes,
    )


def stdin_payload(group: git_attributes.AttributeGroup) -> bytes:
    """Return the NUL-delimited path list for one group's ``--stdin`` query.

    Parameters
    ----------
    group : git_attributes.AttributeGroup
        Group whose paths are queried.

    Returns
    -------
    bytes
        Each path in caller order, filesystem-encoded and NUL-terminated, so a
        path holding a newline or a space reaches Git unchanged.
    """
    return b"".join(os.fsencode(path) + b"\0" for path in group.paths)


def interpret_value(raw: str) -> tuple[str, str]:
    """Return the named state and raw value for one result field.

    Parameters
    ----------
    raw : str
        Decoded third field of one ``git check-attr -z`` record.

    Returns
    -------
    tuple[str, str]
        ``(state, value)``. ``state`` is one of ``set``, ``unset``,
        ``unspecified`` or ``value``; ``value`` is *raw* verbatim.

    Notes
    -----
    Git prints the same field for a negated attribute and for one assigned that
    literal string, so the named state is not proof of negation.
    """
    if raw in NAMED_STATES:
        return raw, raw
    return "value", raw


def _decode_value(raw: bytes, path: str, attribute: str) -> str:
    """Decode one protocol value as strict UTF-8.

    Returns
    -------
    str
        The decoded value.

    Raises
    ------
    git_attributes.GitAttributeError
        If the bytes are not valid UTF-8.
    """
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        msg = (
            f"{ERROR_PREFIX} malformed-output: undecodable value for "
            f"{path!r} attribute {attribute!r}"
        )
        raise git_attributes.GitAttributeError(msg) from exc


def _protocol_fields(
    stdout: object, *, group: git_attributes.AttributeGroup
) -> list[bytes]:
    """Split the NUL-delimited fields before one output terminator.

    Returns
    -------
    list[bytes]
        Every field before the single terminator, in Git's output order.

    Raises
    ------
    git_attributes.GitAttributeError
        If the output is not bytes, lacks its terminator or does not hold
        exactly one triple per requested path and attribute.
    """
    if not isinstance(stdout, bytes):
        msg = f"{ERROR_PREFIX} malformed-output: expected bytes from git check-attr"
        raise git_attributes.GitAttributeError(msg)
    if not stdout.endswith(b"\0"):
        msg = (
            f"{ERROR_PREFIX} malformed-output: git check-attr output for "
            f"repository {group.repository!r} is not NUL-terminated"
        )
        raise git_attributes.GitAttributeError(msg)
    fields = stdout.split(b"\0")[:-1]
    expected = len(group.paths) * len(group.attributes)
    if len(fields) != expected * 3:
        msg = (
            f"{ERROR_PREFIX} malformed-output: expected {expected} records for "
            f"repository {group.repository!r}, received {len(fields) // 3} "
            "complete fields"
        )
        raise git_attributes.GitAttributeError(msg)
    return fields


def parse_check_attr(
    stdout: object, *, group: git_attributes.AttributeGroup
) -> dict[tuple[str, str], tuple[str, str]]:
    r"""Parse one ``git check-attr -z`` result into state and value pairs.

    Parameters
    ----------
    stdout : object
        Raw standard output returned by the process boundary with decoding
        disabled.
    group : git_attributes.AttributeGroup
        Group that produced the query and therefore fixes the expected order.

    Returns
    -------
    dict[tuple[str, str], tuple[str, str]]
        ``(path, attribute)`` mapped to ``(state, value)`` for every requested
        pair.

    Raises
    ------
    git_attributes.GitAttributeError
        If the output is not NUL-terminated bytes, holds a wrong number of
        records, echoes a path or attribute out of order, or carries an
        undecodable value.

    Examples
    --------
    >>> group = git_attributes.AttributeGroup(
    ...     repository="/work", attributes=("merge",), slots=(("q", "a.rs"),)
    ... )
    >>> parse_check_attr(b"a.rs\0merge\0weave\0", group=group)[("a.rs", "merge")]
    ('value', 'weave')
    """
    fields = _protocol_fields(stdout, group=group)
    resolved: dict[tuple[str, str], tuple[str, str]] = {}
    offset = 0
    for path in group.paths:
        for attribute in group.attributes:
            raw_path, raw_attribute, raw_value = fields[offset : offset + 3]
            offset += 3
            if raw_path != os.fsencode(path):
                msg = (
                    f"{ERROR_PREFIX} malformed-output: expected path {path!r} "
                    f"but git check-attr echoed "
                    f"{raw_path.decode('utf-8', 'replace')!r}"
                )
                raise git_attributes.GitAttributeError(msg)
            if raw_attribute != attribute.encode("utf-8"):
                msg = (
                    f"{ERROR_PREFIX} malformed-output: expected attribute "
                    f"{attribute!r} for path {path!r} but git check-attr "
                    "echoed a different attribute"
                )
                raise git_attributes.GitAttributeError(msg)
            resolved[path, attribute] = interpret_value(
                _decode_value(raw_value, path, attribute)
            )
    return resolved


def group_observations(
    group: git_attributes.AttributeGroup,
    resolved: cabc.Mapping[tuple[str, str], tuple[str, str]],
) -> tuple[AttributeObservation, ...]:
    """Correlate parsed results with the requests that asked for them.

    Parameters
    ----------
    group : git_attributes.AttributeGroup
        Group whose slots describe the requested identities.
    resolved : Mapping[tuple[str, str], tuple[str, str]]
        Parsed state and value pairs for the group.

    Returns
    -------
    tuple[AttributeObservation, ...]
        One observation per slot and attribute, slot-major in caller order.
    """
    return tuple(
        AttributeObservation(
            query_id=query_id,
            repository=group.repository,
            path=path,
            attribute=attribute,
            state=resolved[path, attribute][0],
            value=resolved[path, attribute][1],
        )
        for query_id, path in group.slots
        for attribute in group.attributes
    )
