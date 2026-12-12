"""Unit tests for reading the Podman operation trace.

The trace is written by a shell wrapper that several scenarios share, so the
reading has to survive what that arrangement produces: an empty file, lines
from interleaved scenarios, a torn final write, and a file that is not a trace
at all. Each of those is exercised here, because a mis-parsed direction would
silently reverse a put and a fetch, and a line carrying an unexpected field
would carry it into a retained artefact.
"""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

import pytest
from podman_trace_records import TraceError, load_trace, parse_record

if typ.TYPE_CHECKING:
    import collections.abc as cabc


class Line(typ.NamedTuple):
    """The fields of one trace line, as the wrapper writes them.

    Gathered into one value so that a test names only the field it is about:
    the tests here differ in one or two fields each, and a wide keyword list at
    every call site would bury which field that is.
    """

    subcommand: str
    direction: str = "none"
    scenario: str = "ci-1-1-s01"
    status: int = 0
    elapsed_ms: int | None = 5


def _line(line: Line) -> str:
    """Render one trace line as the wrapper writes it."""
    return json.dumps({
        "subcommand": line.subcommand,
        "direction": line.direction,
        "scenario": line.scenario,
        "status": line.status,
        "elapsed_ms": line.elapsed_ms,
    })


class TestParsing:
    """Reading the file the wrapper writes."""

    def _trace(self, tmp_path: Path, lines: cabc.Sequence[str]) -> Path:
        """Write *lines* to a trace file and return its path."""
        path = tmp_path / "podman-operations.jsonl"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_empty_trace_reads_as_no_records(self, tmp_path: Path) -> None:
        """An enabled trace with nothing to say is not an error."""
        assert not load_trace(self._trace(tmp_path, [])), (
            "an empty trace must read as no records"
        )

    def test_blank_lines_are_skipped(self, tmp_path: Path) -> None:
        """A torn final write is a gap, not a malformed record."""
        lines = [_line(Line("mount", status=125)), "", "   "]
        assert len(load_trace(self._trace(tmp_path, lines))) == 1, (
            "blank lines must be skipped, not counted"
        )

    def test_interleaved_scenarios_are_all_kept(self, tmp_path: Path) -> None:
        """Two workers appending to one file do not lose each other's lines."""
        lines = [
            _line(Line("mount", scenario="ci-1-1-s01", status=125)),
            _line(Line("cp", scenario="ci-1-1-s02", direction="to_container")),
            _line(Line("mount", scenario="ci-1-1-s01", status=125)),
        ]
        records = load_trace(self._trace(tmp_path, lines))
        assert [row.scenario for row in records] == [
            "ci-1-1-s01",
            "ci-1-1-s02",
            "ci-1-1-s01",
        ], "every interleaved line must be kept, in order"

    def test_unknown_subcommand_is_refused_with_its_position(
        self, tmp_path: Path
    ) -> None:
        """Only the wrapper's vocabulary reaches the reduction."""
        lines = [_line(Line("mount")), _line(Line("rm"))]
        with pytest.raises(TraceError, match=r":2: unknown subcommand token"):
            load_trace(self._trace(tmp_path, lines))

    def test_unknown_direction_is_refused(self, tmp_path: Path) -> None:
        """A direction outside the vocabulary cannot be counted either way."""
        lines = [_line(Line("cp", direction="sideways"))]
        with pytest.raises(TraceError, match="unknown copy direction"):
            load_trace(self._trace(tmp_path, lines))

    def test_unallowed_field_is_refused_without_repeating_its_name(
        self, tmp_path: Path
    ) -> None:
        """A leaked field is refused, and the message does not reprint it."""
        payload = json.dumps({
            "subcommand": "cp",
            "direction": "to_container",
            "scenario": "ci-1-1-s01",
            "status": 0,
            "elapsed_ms": 5,
            "path": "/home/runner/.ssh/id_ed25519",
        })
        with pytest.raises(TraceError, match="1 unallowed field") as raised:
            load_trace(self._trace(tmp_path, [payload]))
        assert "/home/runner" not in str(raised.value), (
            "the error must not repeat the leaked value"
        )

    def test_malformed_line_is_refused(self, tmp_path: Path) -> None:
        """A line that is not JSON is a failure, not a silent skip."""
        with pytest.raises(TraceError, match="not JSON"):
            load_trace(self._trace(tmp_path, ["{not json"]))

    def test_non_object_line_is_refused(self, tmp_path: Path) -> None:
        """A bare list is not a trace record."""
        with pytest.raises(TraceError, match="not an object"):
            load_trace(self._trace(tmp_path, ["[]"]))

    def test_boolean_status_is_refused(self, tmp_path: Path) -> None:
        """JSON `true` is not an exit status, however integer-like Python finds it."""
        payload = json.dumps({
            "subcommand": "mount",
            "direction": "none",
            "scenario": "ci-1-1-s01",
            "status": True,
            "elapsed_ms": 5,
        })
        with pytest.raises(TraceError, match="status is neither an integer nor null"):
            load_trace(self._trace(tmp_path, [payload]))

    def test_missing_elapsed_is_recorded_as_unknown(self, tmp_path: Path) -> None:
        """A shell without a sub-second clock records null, not zero."""
        lines = [_line(Line("mount", elapsed_ms=None))]
        assert load_trace(self._trace(tmp_path, lines))[0].elapsed_ms is None, (
            "an unsupported clock must record null, not zero"
        )

    def test_success_is_read_from_the_exit_status(self) -> None:
        """The one reading that tells a failed probe from a working fast path."""
        assert parse_record(_line(Line("mount")), "here").succeeded is True, (
            "exit status zero is a successful mount"
        )
        assert (
            parse_record(_line(Line("mount", status=125)), "here").succeeded is False
        ), "a non-zero exit status is a failed mount"

    def test_missing_field_is_refused_by_name(self) -> None:
        """A line the wrapper cannot have written is not read as a default."""
        payload = json.dumps({
            "subcommand": "mount",
            "direction": "none",
            "status": 0,
        })
        with pytest.raises(TraceError, match=r"has no 'elapsed_ms'"):
            parse_record(payload, "here")

    def test_absent_scenario_keeps_its_line(self) -> None:
        """A caller without an instance suffix is grouped, not dropped."""
        payload = json.dumps({
            "subcommand": "cp",
            "direction": "to_container",
            "status": 0,
            "elapsed_ms": 5,
        })
        assert not parse_record(payload, "here").scenario, (
            "a line with no suffix must keep its place, not vanish"
        )

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(5, id="number"),
            pytest.param(["mount"], id="list"),
            pytest.param({"suffix": "ci-1-1"}, id="object"),
        ],
    )
    def test_non_string_scenario_is_refused_with_its_position(
        self, tmp_path: Path, value: object
    ) -> None:
        """A scenario the wrapper cannot write must not be coerced into one.

        The value becomes a dictionary key in the reduction and an unescaped
        cell in the rendered table, so a coercion here would carry the
        writer's own text into a retained artefact.
        """
        lines = [
            _line(Line("mount")),
            json.dumps({
                "subcommand": "mount",
                "direction": "none",
                "scenario": value,
                "status": 0,
                "elapsed_ms": 5,
            }),
        ]
        with pytest.raises(TraceError, match=r":2: scenario is not a string"):
            load_trace(self._trace(tmp_path, lines))

    def test_unreadable_trace_is_refused_as_a_trace_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An unreadable file must reach the caller's declared failure path.

        A raw ``OSError`` would escape the summary command's ``TraceError``
        handler and reach the log as a traceback rather than as a report. Mode
        bits are not enough to stage this, because the gate's harness may run
        as root, which ignores them.
        """
        path = self._trace(tmp_path, [_line(Line("mount"))])

        def refuse(*_arguments: object, **_keywords: object) -> str:
            """Stand in for a read the kernel refuses."""
            message = "permission denied"
            raise PermissionError(message)

        monkeypatch.setattr(Path, "read_text", refuse)
        with pytest.raises(TraceError, match="could not be read"):
            load_trace(path)
