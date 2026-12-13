"""Prometheus text exposition for the CodeGraph metrics, and its publication.

The node_exporter textfile collector reads ``*.prom`` files and attaches no
sample timestamps, so a stale file looks current. :func:`publish` therefore
replaces the file atomically (a temporary file in the same directory, flushed
and synced, then renamed) and the sampler adds its own last-run timestamp.

A :class:`Family` declares, for every label, the complete set of values it may
take. Rendering a sample whose label value is outside that set is an error, so
a path, PID or free-form text cannot become a label however it arrived.
"""

from __future__ import annotations

import dataclasses
import math
import os
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

TEMPORARY_SUFFIX = ".tmp"
"""Temporary files must not end in ``.prom``, or the collector reads them."""


@dataclasses.dataclass(frozen=True, slots=True)
class Sample:
    """One labelled value."""

    value: float
    labels: tuple[tuple[str, str], ...] = ()


@dataclasses.dataclass(frozen=True, slots=True)
class Family:
    """A metric family, its help text and the label values it may carry.

    ``allowed`` maps each label name to its closed vocabulary. A label not
    named there, or a value outside its vocabulary, cannot be rendered.
    """

    name: str
    kind: typ.Literal["gauge", "counter"]
    help_text: str
    samples: tuple[Sample, ...]
    allowed: cabc.Mapping[str, frozenset[str]] = dataclasses.field(default_factory=dict)


def gauge(name: str, help_text: str, value: float, **labels: str) -> Family:
    """Build a single-sample gauge family.

    Returns
    -------
    Family
        The gauge. Each label value is its own one-value vocabulary.
    """
    sample = Sample(value, tuple(labels.items()))
    allowed = {key: frozenset({text}) for key, text in labels.items()}
    return Family(name, "gauge", help_text, (sample,), allowed)


class Meta(typ.NamedTuple):
    """A family's name, type and help text."""

    name: str
    kind: typ.Literal["gauge", "counter"]
    help_text: str


def labelled(meta: Meta, label: str, values: cabc.Mapping[str, float]) -> Family:
    """Build a family with one fixed-vocabulary label.

    Parameters
    ----------
    meta : Meta
        The metric's name, type and help text.
    label : str
        The label's name.
    values : mapping[str, float]
        Every permitted label value mapped to its sample, in render order.

    Returns
    -------
    Family
        A family whose vocabulary is exactly ``values``' keys.
    """
    samples = tuple(Sample(value, ((label, key),)) for key, value in values.items())
    return Family(
        meta.name, meta.kind, meta.help_text, samples, {label: frozenset(values)}
    )


def _escape(text: str) -> str:
    """Escape a label value for the text format.

    Returns
    -------
    str
        ``text`` with backslash, double quote and newline escaped.
    """
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _number(value: float) -> str:
    """Format one sample value, refusing what Prometheus text cannot carry.

    Returns
    -------
    str
        The value as an integer or a ``repr`` float.

    Raises
    ------
    ValueError
        If ``value`` is not finite.
    """
    if isinstance(value, bool) or not math.isfinite(value):
        message = f"sample value {value!r} is not a finite number"
        raise ValueError(message)
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def _render_sample(family: Family, sample: Sample) -> str:
    """Render one sample line after checking its labels against the family.

    Returns
    -------
    str
        The ``name{labels} value`` line.

    Raises
    ------
    ValueError
        If a label or value is outside the family's declared vocabulary.
    """
    pairs = []
    for key, text in sample.labels:
        if text not in family.allowed.get(key, frozenset()):
            message = f"{family.name}: label {key}={text!r} is not in its vocabulary"
            raise ValueError(message)
        pairs.append(f'{key}="{_escape(text)}"')
    braces = "{" + ",".join(pairs) + "}" if pairs else ""
    return f"{family.name}{braces} {_number(sample.value)}"


def render(families: cabc.Iterable[Family]) -> str:
    """Render families as Prometheus text exposition format.

    Parameters
    ----------
    families : iterable[Family]
        The families to render; a family without samples is omitted entirely,
        so an unavailable measurement is absent rather than zero.

    Returns
    -------
    str
        The document, ending in a newline.

    Raises
    ------
    ValueError
        If a counter is not named ``*_total`` or a label is off-vocabulary.
    """
    lines: list[str] = []
    for family in families:
        if not family.samples:
            continue
        if family.kind == "counter" and not family.name.endswith("_total"):
            message = f"counter {family.name} must end in _total"
            raise ValueError(message)
        lines.extend([
            f"# HELP {family.name} {family.help_text}",
            f"# TYPE {family.name} {family.kind}",
        ])
        lines.extend(_render_sample(family, sample) for sample in family.samples)
    return "\n".join(lines) + "\n"


class DurabilityUnconfirmedError(OSError):
    """The new textfile replaced the old one, but its rename may not be durable."""


def publish(path: pathlib.Path, document: str) -> None:
    """Atomically replace ``path`` with ``document``.

    The temporary file lives in the same directory so the rename cannot cross
    a filesystem, and is flushed and synced before it replaces the target, so
    the collector reads either the whole old file or the whole new one.

    Parameters
    ----------
    path : pathlib.Path
        The ``*.prom`` file the collector reads.
    document : str
        The complete exposition text.

    Raises
    ------
    DurabilityUnconfirmedError
        If the directory sync failed after the rename: the new file is in
        place, but a crash might still bring the old one back.
    """
    temporary = path.with_name(f".{path.name}{TEMPORARY_SUFFIX}")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            handle.write(document)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.chmod(0o644)
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    try:
        _sync_directory(path.parent)
    except OSError as error:
        message = f"{error.strerror or 'I/O error'} while syncing {path.parent.name}"
        raise DurabilityUnconfirmedError(error.errno, message) from error


def _sync_directory(directory: pathlib.Path) -> None:
    """Sync ``directory`` so the rename itself survives a crash."""
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
