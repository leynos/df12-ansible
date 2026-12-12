"""Validate and coalesce batched Git attribute queries.

Git decides attribute precedence from the system, global, per-directory and
per-repository files, so this module never reimplements that order. It validates
one caller request and coalesces compatible groups so one Git process can answer
every path in a group. ``git_attribute_protocol`` builds and interprets that
process's NUL-delimited ``check-attr -z`` output. Only
``git_attribute_info`` uses these helpers.

Examples
--------
>>> query = AttributeQuery(
...     query_id="repo",
...     repository="/work",
...     paths=("a.rs",),
...     attributes=("merge",),
... )
>>> coalesce_queries([query])[0].paths
('a.rs',)
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses as dc
import re
from pathlib import PurePosixPath

ERROR_PREFIX = "[git-attribute]"
# Git accepts attribute names built from these characters and will not accept a
# leading ``-``, which its command-line parser would read as an option.
_ATTRIBUTE_NAME = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_.-]*")

# Ansible's nested suboption validation runs before ``validate_queries``, but it
# cannot express the cross-entry rules: repeated ids, repeated paths within a
# query or the same path twice for one repository and attribute vector. Both
# layers stay in place so an ambiguous request is always rejected. The spec is
# data Ansible interprets, so it is typed only as the mapping it literally is.
QUERIES_SPEC: dict[str, object] = {
    "type": "list",
    "elements": "dict",
    "required": True,
    "options": {
        "id": {"type": "str", "required": True},
        "repository": {"type": "str", "required": True},
        "paths": {"type": "list", "elements": "str", "required": True},
        "attributes": {"type": "list", "elements": "str", "required": True},
    },
}


class GitAttributeError(Exception):
    """Report an invalid Git attribute request or unusable protocol output."""


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class AttributeQuery:
    """One caller request: a repository, path vector and attribute vector.

    Attributes
    ----------
    query_id : str
        Caller identity echoed on every observation this query produces.
    repository : str
        Absolute path to the repository work tree.
    paths : tuple[str, ...]
        Paths relative to *repository*, in the caller's order.
    attributes : tuple[str, ...]
        Git attribute names to resolve, in the caller's order.
    """

    query_id: str
    repository: str
    paths: tuple[str, ...]
    attributes: tuple[str, ...]


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class AttributeGroup:
    """Queries that share one repository and ordered attribute vector.

    Attributes
    ----------
    repository : str
        Absolute path to the repository work tree.
    attributes : tuple[str, ...]
        Attribute vector every query in the group shares, in caller order.
    slots : tuple[tuple[str, str], ...]
        ``(query_id, path)`` pairs in first-appearance order. One observation
        is produced per slot and attribute, so every requested result keeps the
        identity of the query that asked for it. A caller that interleaves
        repositories therefore receives grouped results, and must rebuild its
        own order from the queries it submitted.
    """

    repository: str
    attributes: tuple[str, ...]
    slots: tuple[tuple[str, str], ...]

    @property
    def paths(self) -> tuple[str, ...]:
        """The unique request paths in first-appearance order."""
        return tuple(dict.fromkeys(path for _, path in self.slots))

    @property
    def query_ids(self) -> tuple[str, ...]:
        """The request identities in first-appearance order."""
        return tuple(dict.fromkeys(query_id for query_id, _ in self.slots))


def _require_sequence(
    value: object, *, where: str
) -> list[object] | tuple[object, ...]:
    """Return a list or tuple input, rejecting every other container.

    Returns
    -------
    list[object] | tuple[object, ...]
        The supplied sequence.

    Raises
    ------
    GitAttributeError
        If *value* is not a list or tuple, or is text.
    """
    if not isinstance(value, (list, tuple)):
        msg = f"{ERROR_PREFIX} {where}: must be a list"
        raise GitAttributeError(msg)
    return value


def _require_text(value: object, *, where: str) -> str:
    """Return a non-blank NUL-free string input.

    Returns
    -------
    str
        The supplied text, unchanged.

    Raises
    ------
    GitAttributeError
        If *value* is not a non-blank string or contains a NUL byte.
    """
    if not isinstance(value, str) or not value.strip():
        msg = f"{ERROR_PREFIX} {where}: must be a non-empty string"
        raise GitAttributeError(msg)
    if "\0" in value:
        msg = f"{ERROR_PREFIX} {where}: must not contain a NUL byte"
        raise GitAttributeError(msg)
    return value


def _reject_duplicates(values: cabc.Sequence[str], *, where: str, noun: str) -> None:
    """Reject repeated entries in one vector.

    Raises
    ------
    GitAttributeError
        If *values* contains a repeated entry.
    """
    seen: set[str] = set()
    for value in values:
        if value in seen:
            msg = f"{ERROR_PREFIX} {where}: duplicate {noun} {value!r}"
            raise GitAttributeError(msg)
        seen.add(value)


@dc.dataclass(frozen=True, slots=True)
class _VectorRule:
    """The per-entry rule that distinguishes one query vector from another."""

    field: str
    noun: str
    accepts: cabc.Callable[[str], bool]
    reason: str


_PATH_RULE = _VectorRule(
    "paths",
    "path",
    lambda path: not PurePosixPath(path).is_absolute(),
    "must be relative to the repository work tree",
)
_ATTRIBUTE_RULE = _VectorRule(
    "attributes",
    "attribute",
    lambda name: _ATTRIBUTE_NAME.fullmatch(name) is not None,
    "is not a valid Git attribute name",
)


def _validate_vector(value: object, index: int, rule: _VectorRule) -> tuple[str, ...]:
    """Validate one non-empty, duplicate-free string vector.

    Returns
    -------
    tuple[str, ...]
        Validated entries in request order.

    Raises
    ------
    GitAttributeError
        If the vector is empty, holds a non-string or rejected entry, or
        repeats an entry.
    """
    where = f"queries[{index}].{rule.field}"
    entries = _require_sequence(value, where=where)
    if not entries:
        msg = f"{ERROR_PREFIX} {where}: at least one {rule.noun} is required"
        raise GitAttributeError(msg)
    validated = tuple(
        _require_text(entry, where=f"{where}[{offset}]")
        for offset, entry in enumerate(entries)
    )
    for entry in validated:
        if not rule.accepts(entry):
            msg = f"{ERROR_PREFIX} {where}: {entry!r} {rule.reason}"
            raise GitAttributeError(msg)
    _reject_duplicates(validated, where=where, noun=rule.noun)
    return validated


def _validate_paths(value: object, index: int) -> tuple[str, ...]:
    """Validate one query's relative path vector.

    Returns
    -------
    tuple[str, ...]
        Validated paths in request order.
    """
    return _validate_vector(value, index, _PATH_RULE)


def _validate_attributes(value: object, index: int) -> tuple[str, ...]:
    """Validate one query's Git attribute-name vector.

    Returns
    -------
    tuple[str, ...]
        Validated names in request order.
    """
    return _validate_vector(value, index, _ATTRIBUTE_RULE)


def _validate_query(entry: object, index: int) -> AttributeQuery:
    """Validate one structured query mapping.

    Returns
    -------
    AttributeQuery
        The validated request.

    Raises
    ------
    GitAttributeError
        If the entry is not a mapping or one of its fields is invalid.
    """
    if not isinstance(entry, cabc.Mapping):
        msg = f"{ERROR_PREFIX} queries[{index}]: must be a mapping"
        raise GitAttributeError(msg)
    return AttributeQuery(
        query_id=_require_text(entry.get("id"), where=f"queries[{index}].id"),
        repository=_require_text(
            entry.get("repository"), where=f"queries[{index}].repository"
        ),
        paths=_validate_paths(entry.get("paths"), index),
        attributes=_validate_attributes(entry.get("attributes"), index),
    )


def _validate_repositories(queries: cabc.Sequence[AttributeQuery]) -> None:
    """Reject repositories that are not absolute paths.

    Raises
    ------
    GitAttributeError
        If any repository is a relative path.
    """
    for index, query in enumerate(queries):
        if not PurePosixPath(query.repository).is_absolute():
            msg = (
                f"{ERROR_PREFIX} queries[{index}].repository: "
                f"{query.repository!r} must be an absolute path"
            )
            raise GitAttributeError(msg)


def validate_queries(queries: object) -> tuple[AttributeQuery, ...]:
    """Validate and normalise the module's ``queries`` argument.

    Parameters
    ----------
    queries : object
        Raw structured query list supplied by the caller.

    Returns
    -------
    tuple[AttributeQuery, ...]
        Validated requests in caller order.

    Raises
    ------
    GitAttributeError
        If the request list is empty, a field has the wrong shape, an identity
        repeats, a path or attribute repeats within a request, a repository is
        relative or an attribute name is invalid.

    Examples
    --------
    >>> validate_queries([{
    ...     "id": "repo",
    ...     "repository": "/work",
    ...     "paths": ["a.rs"],
    ...     "attributes": ["merge"],
    ... }])[0].repository
    '/work'
    """
    entries = _require_sequence(queries, where="queries")
    if not entries:
        msg = f"{ERROR_PREFIX} queries: at least one query group is required"
        raise GitAttributeError(msg)
    validated = tuple(
        _validate_query(entry, index) for index, entry in enumerate(entries)
    )
    identifiers = [query.query_id for query in validated]
    _reject_duplicates(identifiers, where="queries", noun="query id")
    _validate_repositories(validated)
    return validated


@dc.dataclass(slots=True)
class _GroupBuilder:
    """Accumulate one group's ordered slots and its per-path owner."""

    slots: list[tuple[str, str]] = dc.field(default_factory=list)
    owners: dict[str, str] = dc.field(default_factory=dict)


def _claim_path(builder: _GroupBuilder, query: AttributeQuery, path: str) -> None:
    """Add one query's path to its group, rejecting a second claim.

    Raises
    ------
    GitAttributeError
        If another query in the same group already requests *path*.
    """
    owner = builder.owners.get(path)
    if owner is not None:
        msg = (
            f"{ERROR_PREFIX} duplicate-path: queries {owner!r} and "
            f"{query.query_id!r} both request {path!r} in repository "
            f"{query.repository!r} with attributes {list(query.attributes)!r}"
        )
        raise GitAttributeError(msg)
    builder.owners[path] = query.query_id
    builder.slots.append((query.query_id, path))


def coalesce_queries(
    queries: cabc.Sequence[AttributeQuery],
) -> tuple[AttributeGroup, ...]:
    """Coalesce requests that one ``git check-attr`` process can answer.

    A path requested twice for one group raises ``GitAttributeError``.

    Parameters
    ----------
    queries : Sequence[AttributeQuery]
        Validated requests in caller order.

    Returns
    -------
    tuple[AttributeGroup, ...]
        Groups in first-appearance order. Requests sharing a repository and
        attribute vector share one group; slots keep caller order.

    Examples
    --------
    >>> first = AttributeQuery(
    ...     query_id="a", repository="/w", paths=("a.rs",), attributes=("m",)
    ... )
    >>> second = AttributeQuery(
    ...     query_id="b", repository="/w", paths=("b.rs",), attributes=("m",)
    ... )
    >>> [group.query_ids for group in coalesce_queries([first, second])]
    [('a', 'b')]
    """
    builders: dict[tuple[str, tuple[str, ...]], _GroupBuilder] = {}
    for query in queries:
        key = (query.repository, query.attributes)
        builder = builders.setdefault(key, _GroupBuilder())
        for path in query.paths:
            _claim_path(builder, query, path)
    return tuple(
        AttributeGroup(repository=key[0], attributes=key[1], slots=tuple(builder.slots))
        for key, builder in builders.items()
    )
