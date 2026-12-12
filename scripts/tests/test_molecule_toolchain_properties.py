"""Property tests for the toolchain fingerprint and its divergence flag.

Two invariants carry the toolchain evidence. The fingerprint must identify a
resolved version set regardless of how it was listed or spelled, yet change
when any version does; and the rendered summary must flag a probe exactly when
it disagrees with the *first* reading of its project. Example tests pin single
shapes; these generate the orderings, spellings and journal interleavings that
a handwritten case would not think to try.
"""

from __future__ import annotations

import typing as typ

from hypothesis import given
from hypothesis import strategies as st
from molecule_toolchain_probe import DistributionReading, fingerprint
from molecule_toolchain_project import normalize_name
from molecule_toolchain_summary import fingerprint_lines

if typ.TYPE_CHECKING:
    import collections.abc as cabc

SEPARATORS: typ.Final = "-_."
DIFFERS_FLAG: typ.Final = "**DIFFERS**"
PROJECT_PATHS: typ.Final = ("scenario", "bdd", "tools")

# Lower-case segments keep the normalized form a pure function of the segments,
# which lets the strategies reason about distinctness without calling the
# function under test.
segments_strategy: typ.Final = st.lists(
    st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=6),
    min_size=1,
    max_size=3,
)
versions_strategy: typ.Final = st.lists(
    st.integers(min_value=0, max_value=30), min_size=1, max_size=4
).map(lambda parts: ".".join(str(part) for part in parts))
fingerprints_strategy: typ.Final = st.sampled_from(("aaaa", "bbbb", "cccc"))


def _canonical(segments: cabc.Sequence[str]) -> str:
    """Return the PEP 503 form of a name built from the given segments."""
    return "-".join(segments)


@st.composite
def spellings(draw: st.DrawFn, segments: cabc.Sequence[str]) -> str:
    """Draw one valid spelling of a distribution name.

    Parameters
    ----------
    draw
        The Hypothesis draw function.
    segments
        The lower-case alphanumeric segments the name is made of.

    Returns
    -------
    str
        The segments joined by runs of ``-``, ``_`` and ``.`` and re-cased at
        random, so every result normalizes to the same canonical name.
    """
    run = st.text(alphabet=SEPARATORS, min_size=1, max_size=3)
    parts = [segments[0]]
    for segment in segments[1:]:
        parts.extend([draw(run), segment])
    flips = st.booleans()
    return "".join(
        character.upper() if draw(flips) else character for character in "".join(parts)
    )


@st.composite
def reading_sets(draw: st.DrawFn) -> list[DistributionReading]:
    """Draw readings whose normalized names are all distinct.

    Parameters
    ----------
    draw
        The Hypothesis draw function.

    Returns
    -------
    list[DistributionReading]
        At least one reading; distinct names stop a duplicate masking a change.
    """
    named = draw(
        st.lists(
            st.tuples(segments_strategy, versions_strategy),
            min_size=1,
            max_size=6,
            unique_by=lambda pair: _canonical(pair[0]),
        )
    )
    return [DistributionReading(_canonical(seg), ver) for seg, ver in named]


@given(data=st.data(), readings=reading_sets())
def test_fingerprint_ignores_reading_order(
    data: st.DataObject, readings: list[DistributionReading]
) -> None:
    """Any permutation of the same readings yields the same fingerprint.

    Parameters
    ----------
    data
        Interactive draw source for the permutation.
    readings
        The readings to permute.
    """
    shuffled = data.draw(st.permutations(readings))
    assert fingerprint(shuffled) == fingerprint(readings), (
        f"reordering {readings} as {shuffled} changed the fingerprint"
    )


@given(data=st.data(), readings=reading_sets())
def test_fingerprint_ignores_name_spelling(
    data: st.DataObject, readings: list[DistributionReading]
) -> None:
    """Re-casing names and swapping separators leaves the fingerprint alone.

    Parameters
    ----------
    data
        Interactive draw source for the respellings.
    readings
        The readings whose names are respelled.
    """
    respelled = [
        DistributionReading(
            data.draw(spellings(reading.name.split("-"))), reading.version
        )
        for reading in readings
    ]
    assert [normalize_name(r.name) for r in respelled] == [r.name for r in readings], (
        "the generated spellings did not normalize back to the original names"
    )
    assert fingerprint(respelled) == fingerprint(readings), (
        f"respelling {readings} as {respelled} changed the fingerprint"
    )


@given(data=st.data(), readings=reading_sets())
def test_fingerprint_changes_with_any_version(
    data: st.DataObject, readings: list[DistributionReading]
) -> None:
    """Changing one reading's version to another string changes the fingerprint.

    Parameters
    ----------
    data
        Interactive draw source for the reading and its replacement version.
    readings
        The readings, one of which is altered.
    """
    index = data.draw(st.integers(min_value=0, max_value=len(readings) - 1))
    replacement = data.draw(
        versions_strategy.filter(lambda version: version != readings[index].version)
    )
    changed = list(readings)
    changed[index] = DistributionReading(readings[index].name, replacement)
    assert fingerprint(changed) != fingerprint(readings), (
        f"changing {readings[index]} to version {replacement} kept the fingerprint"
    )


@st.composite
def journals(draw: st.DrawFn) -> list[dict[str, typ.Any]]:
    """Draw a journal of probe records interleaved with other record kinds.

    Parameters
    ----------
    draw
        The Hypothesis draw function.

    Returns
    -------
    list[dict[str, Any]]
        Records in journal order; each probe carries a unique ``context`` so a
        rendered line can be matched back to the record that produced it.
    """
    kinds = draw(st.lists(st.sampled_from(("probe", "verify", "lock")), max_size=12))
    records: list[dict[str, typ.Any]] = []
    for position, kind in enumerate(kinds):
        record: dict[str, typ.Any] = {"kind": kind, "context": f"ctx-{position}"}
        if kind == "probe":
            record.update(
                fingerprint=draw(fingerprints_strategy),
                package_count=draw(st.integers(min_value=0, max_value=99)),
                project={
                    "path": draw(st.sampled_from(PROJECT_PATHS)),
                    "lock": "digest",
                    "extra": "none",
                },
            )
        records.append(record)
    return records


def _expected_flags(records: cabc.Sequence[dict[str, typ.Any]]) -> list[bool]:
    """Model the divergence flag of each probe against its project's baseline."""
    baselines: dict[str, str] = {}
    flags: list[bool] = []
    for record in records:
        if record["kind"] != "probe":
            continue
        path, reading = record["project"]["path"], record["fingerprint"]
        if path not in baselines:
            baselines[path] = reading
        flags.append(baselines[path] != reading)
    return flags


@given(records=journals())
def test_divergence_compares_with_first_reading_per_project(
    records: list[dict[str, typ.Any]],
) -> None:
    """A probe is flagged iff it differs from its project's first reading.

    Parameters
    ----------
    records
        A generated journal, including records that are not probes.
    """
    probes = [record for record in records if record["kind"] == "probe"]
    lines = fingerprint_lines(records)
    assert len(lines) == len(probes), (
        f"expected {len(probes)} lines for the probes, got {len(lines)}: {lines}"
    )
    for record, line, is_flagged in zip(
        probes, lines, _expected_flags(records), strict=True
    ):
        assert f"`{record['context']}`" in line, (
            f"line {line!r} is out of order for {record['context']}"
        )
        assert (DIFFERS_FLAG in line) is is_flagged, (
            f"line {line!r} should{'' if is_flagged else ' not'} be flagged "
            f"against the first reading of {record['project']['path']}"
        )


@given(records=journals())
def test_non_probe_records_render_no_lines(
    records: list[dict[str, typ.Any]],
) -> None:
    """Dropping the probes leaves nothing for the fingerprint section.

    Parameters
    ----------
    records
        A generated journal whose probes are filtered out before rendering.
    """
    others = [record for record in records if record["kind"] != "probe"]
    assert not fingerprint_lines(others), (
        f"non-probe records {others} produced fingerprint lines"
    )
