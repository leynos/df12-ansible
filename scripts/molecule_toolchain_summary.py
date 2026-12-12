"""Render the toolchain journal as the Markdown evidence a CI run publishes.

The journal holds one JSON line per recorded judgement — a lock check or an
environment probe. This module turns those lines into the section headings a
reader of a retained job summary sees, and it is deliberately separate from
``molecule_toolchain_report``: the reporter's command verbs need ``argparse``,
``os`` and a live process environment, while rendering needs nothing but the
records themselves. Splitting them keeps each module under the repository's
module-length ceiling and lets the renderer be read on its own terms. See
:mod:`molecule_toolchain_report` for the command-line entry point.
"""

from __future__ import annotations

import json
import typing as typ

from molecule_toolchain_project import ToolchainReportError

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

__all__ = ["fingerprint_lines", "lock_lines", "read_records", "render", "summary_lines"]


def read_records(path: Path) -> list[dict[str, typ.Any]]:
    """Return the journal's records, in the order they were appended.

    Returns
    -------
    list[dict[str, Any]]
        One mapping per parseable line. A line that is not a JSON object is
        skipped rather than raised on: the journal sits on the retained-log
        path, and a summary that refused to render because a partial write
        landed beside it would lose the evidence it exists to publish.

    Raises
    ------
    ToolchainReportError
        The journal named by the environment is not readable.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        message = f"toolchain journal {path} could not be read: {error}"
        raise ToolchainReportError(message) from error
    records: list[dict[str, typ.Any]] = []
    for line in text.splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict):
            records.append(typ.cast("dict[str, typ.Any]", record))
    return records


def _agreement_note(record: dict[str, typ.Any]) -> str:
    """Render the lock corroboration of one probe record, if it has any.

    The fingerprint says two runs saw the same libraries; this says the run
    that produced it actually came from the lock beside it. A reader needs both
    before the fingerprint can be called evidence of a reproducible toolchain,
    so a disagreement is spelled out rather than summarised as a boolean: a
    bare "not ok" would send them to the journal to find out which package
    moved, which is the work this note exists to save.

    Returns
    -------
    str
        A trailing clause naming what did not corroborate, or the empty string
        when the record carried no project or agreed with its lock.
    """
    agreement = typ.cast("dict[str, typ.Any]", record.get("lock_agreement") or {})
    if not agreement:
        return ""
    if agreement.get("ok"):
        return f", {agreement.get('checked', 0)} readings corroborated"
    unknown = ", ".join(agreement.get("missing", [])) or "none"
    drifted = ", ".join(agreement.get("mismatched", [])) or "none"
    return f" **NOT FROM LOCK** (absent: {unknown}; differing: {drifted})"


def _divergence(seen: dict[str, str], identity: str, fingerprint: str) -> str:
    """Return the disagreement flag for one probe, recording its resolution.

    The first reading of a project records its fingerprint and is never
    flagged; the flag describes a *later* reading disagreeing with the
    baseline, so a differing reading must not replace it.

    Returns
    -------
    str
        A flag naming the project when this reading resolved differently from
        the earlier probe, or the empty string for a first reading or one that
        agrees.
    """
    previous = seen.setdefault(identity, fingerprint)
    if previous == fingerprint:
        return ""
    return f" **DIFFERS** from the earlier `{identity}` probe"


def _probe_line(record: dict[str, typ.Any], divergence: str) -> str:
    """Render one probe record as a Markdown bullet.

    Returns
    -------
    str
        The bullet naming the probe's context, its selected driver extra, the
        resolution and its lock corroboration.
    """
    project = typ.cast("dict[str, typ.Any]", record.get("project") or {})
    context = record.get("context", "unknown")
    fingerprint = str(record.get("fingerprint", "unknown"))
    count = record.get("package_count", 0)
    lock = project.get("lock") or "unrecorded"
    extra = project.get("extra") or "none"
    return (
        f"- `{context}`: fingerprint `{fingerprint}`, {count} packages, "
        f"lock `{lock}`, extra `{extra}`{divergence}{_agreement_note(record)}"
    )


def _kind_records(
    records: cabc.Iterable[dict[str, typ.Any]], kind: str
) -> cabc.Iterator[dict[str, typ.Any]]:
    """Yield the journal records of one kind, in the order they were appended.

    The journal interleaves lock judgements and environment probes, and each
    renderer wants only its own kind. Filtering in one place keeps the two
    renderers from restating the same skip rule.

    Returns
    -------
    Iterator[dict[str, Any]]
        The records whose ``kind`` matches.
    """
    return (record for record in records if record.get("kind") == kind)


def fingerprint_lines(records: cabc.Iterable[dict[str, typ.Any]]) -> list[str]:
    """Render one line per probed environment, naming its resolution.

    A record whose fingerprint differs from an earlier probe of the *same*
    project is flagged. The lane probes the scenario project once for its
    explicit setup step and again through the gate, so those two readings must
    agree; a difference there means the runs were not driven by one resolution,
    which is precisely the confusion this evidence exists to remove.

    The comparison is per project rather than across the whole journal, because
    the two projects are separate resolutions that must differ: flagging the
    BDD environment for not matching the scenario one would be a permanent
    false alarm, and a flag that always fires is one a reader learns to ignore.

    Returns
    -------
    list[str]
        Markdown bullets, one per probe record, carrying the context, the
        selected driver extra, the fingerprint and the lock digest, plus a
        disagreement flag where two probes of one project differ.
    """
    lines: list[str] = []
    seen: dict[str, str] = {}
    for record in _kind_records(records, "probe"):
        project = typ.cast("dict[str, typ.Any]", record.get("project") or {})
        identity = str(project.get("path") or record.get("context", "unknown"))
        fingerprint = str(record.get("fingerprint", "unknown"))
        lines.append(_probe_line(record, _divergence(seen, identity, fingerprint)))
    return lines


def _lock_line(record: dict[str, typ.Any]) -> str:
    """Render one lock judgement as a Markdown bullet.

    Returns
    -------
    str
        The bullet naming the project, the manifest version, whether the lock
        agrees, and the locked version.
    """
    verdict = "agrees" if record.get("ok") else "drifted"
    project = record.get("project", "unknown")
    manifest = record.get("manifest_version") or "unversioned"
    locked = record.get("locked_version") or "unversioned"
    return f"- `{project}`: manifest {manifest} {verdict} lock {locked}"


def lock_lines(records: cabc.Iterable[dict[str, typ.Any]]) -> list[str]:
    """Render one line per verified lock, naming any requirement that drifted.

    Returns
    -------
    list[str]
        Markdown bullets, one per lock judgement.
    """
    return [_lock_line(record) for record in _kind_records(records, "lock")]


def summary_lines(records: cabc.Iterable[dict[str, typ.Any]]) -> list[str]:
    """Render the toolchain and lock sections for a journal's records.

    A journal with no probe record still renders a heading, so a summary that
    ran before anything was recorded is legible as such rather than missing.

    Returns
    -------
    list[str]
        The Markdown lines, ending at the last rendered bullet.
    """
    fingerprints = fingerprint_lines(records)
    locks = lock_lines(records)
    lines = ["### Resolved toolchain", "", *(fingerprints or ["- no probe recorded"])]
    if locks:
        lines.extend(["", "### Lock freshness", "", *locks])
    return lines


def render(records: cabc.Iterable[dict[str, typ.Any]]) -> str:
    """Render a journal's records as the Markdown summary text.

    Returns
    -------
    str
        The summary, ending in a newline so it can be written whole to a file.
    """
    return "\n".join(summary_lines(records)) + "\n"
