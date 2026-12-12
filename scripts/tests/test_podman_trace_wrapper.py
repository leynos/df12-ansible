"""Tests for the `podman` shim that traces every container call.

The shim sits on `PATH` ahead of the real binary, so the failure that matters
is not a wrong count: it is a shim that breaks a working lane. These tests run
the real script as a child process against a stand-in binary and assert that
argv, streams and the exit status pass through unchanged, that the record
carries only the closed vocabulary, and that a misconfigured shim fails loudly
rather than silently running the wrong binary.

The wrapper derives one thing that is easy to get backwards: which side of a
`podman cp` is the container. A reversed reading would report a put as a fetch
and quietly invert the measurement, so both directions are pinned here.
"""

from __future__ import annotations

import json
import os
import subprocess
import typing as typ
from pathlib import Path

import pytest
from podman_trace_records import TraceRecord, load_trace

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# Resolved from this file rather than from the working directory, because a
# test that passes this path to `subprocess.run` must find the wrapper whatever
# directory the suite was invoked from.
WRAPPER = Path(__file__).resolve().parents[1] / "podman-trace" / "podman"
REAL_BINARY_VARIABLE = "PODMAN_TRACE_REAL_BINARY"
TRACE_FILE_VARIABLE = "PODMAN_TRACE_FILE"
SUFFIX_VARIABLE = "MOLECULE_INSTANCE_SUFFIX"
TMPDIR_VARIABLE = "TMPDIR"
EXIT_MISSING_REAL_BINARY = 127
# The wrapper's own report that the trace could not be appended to. Nothing
# else it prints begins this way.
APPEND_FAILURE_NOTICE = "podman-trace: could not append to the trace file"


def _stand_in(tmp_path: Path, script: str) -> Path:
    """Write an executable stand-in for the real binary and return its path."""
    binary = tmp_path / "stand-in"
    binary.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    binary.chmod(0o755)
    return binary


class RunCase(typ.NamedTuple):
    """One controlled invocation of the shim.

    Cases differ only in which variables the shim is handed, so they are named
    here rather than repeated as a wide argument list at each call site. The
    environment is inherited apart from these three: a test child that ran in a
    scrubbed environment would not be the child a lane runs.
    """

    binary: Path | None = None
    trace: Path | None = None
    suffix: str | None = "ci-1-1"
    tmpdir: Path | None = None


# A case that names a suffixed scenario and no binary, which is the shouting
# case. Held as a singleton because the default argument must not be a call.
_UNARMED = RunCase()


def _run(
    arguments: cabc.Sequence[str],
    case: RunCase = _UNARMED,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the shim with a controlled environment and return the result."""
    environment = dict(os.environ)
    environment.pop(REAL_BINARY_VARIABLE, None)
    environment.pop(TRACE_FILE_VARIABLE, None)
    environment.pop(SUFFIX_VARIABLE, None)
    environment.pop(TMPDIR_VARIABLE, None)
    if case.binary is not None:
        environment[REAL_BINARY_VARIABLE] = str(case.binary)
    if case.trace is not None:
        environment[TRACE_FILE_VARIABLE] = str(case.trace)
    if case.suffix is not None:
        environment[SUFFIX_VARIABLE] = case.suffix
    if case.tmpdir is not None:
        environment[TMPDIR_VARIABLE] = str(case.tmpdir)
    # The wrapper itself is addressed by its absolute path, and a case that
    # names a directory only changes what the child's *own* relative paths
    # would resolve to.
    return subprocess.run(
        [str(WRAPPER), *arguments],
        capture_output=True,
        text=True,
        env=environment,
        cwd=cwd,
        check=False,
    )


def _records(trace: Path) -> list[TraceRecord]:
    """Return the records the shim wrote."""
    return list(load_trace(trace))


class TestPassThrough:
    """The shim must be invisible to the caller except for the trace."""

    def test_exit_status_is_preserved(self, tmp_path: Path) -> None:
        """A failing container command must still fail the caller."""
        binary = _stand_in(tmp_path, "exit 125")
        result = _run(
            ["mount", "abc"], RunCase(binary=binary, trace=tmp_path / "t.jsonl")
        )
        assert result.returncode == 125, (
            "the wrapped command's exit status must be the shim's own"
        )

    def test_streams_pass_through_unchanged(self, tmp_path: Path) -> None:
        """The shim must not consume or reorder the command's output."""
        binary = _stand_in(tmp_path, "printf 'to stdout\\n'; printf 'to stderr\\n' >&2")
        result = _run(["info"], RunCase(binary=binary, trace=tmp_path / "t.jsonl"))
        assert result.stdout == "to stdout\n", "stdout must reach the caller"
        assert result.stderr == "to stderr\n", "stderr must reach the caller"

    def test_arguments_reach_the_real_binary(self, tmp_path: Path) -> None:
        """The argument vector must be forwarded verbatim, option-like operands too."""
        binary = _stand_in(tmp_path, 'printf "%s\\n" "$@"')
        result = _run(
            ["cp", "--pause=false", "host path", "abc:/dest"],
            RunCase(binary=binary, trace=tmp_path / "t.jsonl"),
        )
        assert result.stdout.splitlines() == [
            "cp",
            "--pause=false",
            "host path",
            "abc:/dest",
        ], "every argument must reach the real binary unchanged"

    def test_missing_real_binary_fails_loudly(self, tmp_path: Path) -> None:
        """An unarmed shim must not silently run a binary from PATH."""
        result = _run(["info"], RunCase(trace=tmp_path / "t.jsonl"))
        assert result.returncode == EXIT_MISSING_REAL_BINARY, (
            "a shim with no real binary must refuse rather than run something else"
        )
        assert "PODMAN_TRACE_REAL_BINARY" in result.stderr, (
            "the refusal must name the variable that is missing"
        )

    def test_the_shim_is_found_from_another_working_directory(
        self, tmp_path: Path
    ) -> None:
        """The suite must find the shim whatever directory it runs from.

        A path relative to the process's working directory works only when the
        suite is invoked from the repository root, and fails with
        ``FileNotFoundError`` anywhere else.
        """
        trace = tmp_path / "t.jsonl"
        binary = _stand_in(tmp_path, "exit 0")
        empty = tmp_path / "elsewhere"
        empty.mkdir()
        result = _run(["info"], RunCase(binary=binary, trace=trace), cwd=empty)
        assert result.returncode == 0, (
            "the shim must be executable from a working directory outside the tree"
        )
        assert len(_records(trace)) == 1, (
            "the call must still be recorded from another directory"
        )


class TestRecord:
    """The retained line is the whole measurement, so it is asserted exactly."""

    def test_only_the_closed_vocabulary_is_recorded(self, tmp_path: Path) -> None:
        """A path, argument or environment value must not reach the artefact."""
        trace = tmp_path / "t.jsonl"
        binary = _stand_in(tmp_path, "exit 0")
        _run(
            ["cp", "/home/runner/.ssh/id_ed25519", "abc:/dest"],
            RunCase(binary=binary, trace=trace),
        )
        written = json.loads(trace.read_text(encoding="utf-8").strip())
        assert set(written) == {
            "subcommand",
            "direction",
            "scenario",
            "status",
            "elapsed_ms",
        }, "the record must carry exactly the closed vocabulary"
        assert "runner" not in trace.read_text(encoding="utf-8"), (
            "no argument text may reach the trace"
        )

    @pytest.mark.parametrize(
        ("arguments", "expected"),
        [
            (("cp", "/host/file", "abc:/dest"), "to_container"),
            (("cp", "abc:/src", "/host/file"), "from_container"),
            (("cp", "./rel", "abc:/dest"), "to_container"),
        ],
    )
    def test_copy_direction_is_read_from_the_container_operand(
        self, tmp_path: Path, arguments: tuple[str, ...], expected: str
    ) -> None:
        """A reversed reading would report a put as a fetch."""
        trace = tmp_path / "t.jsonl"
        binary = _stand_in(tmp_path, "exit 0")
        _run(arguments, RunCase(binary=binary, trace=trace))
        records = _records(trace)
        assert len(records) == 1, "one call must write one record"
        assert records[0].direction == expected, (
            f"{arguments!r} must be recorded as {expected}"
        )

    def test_subcommand_vocabulary_collapses_everything_else(
        self, tmp_path: Path
    ) -> None:
        """A subcommand outside the vocabulary must not reach the artefact."""
        trace = tmp_path / "t.jsonl"
        binary = _stand_in(tmp_path, "exit 0")
        for arguments in (["rm", "-f", "abc"], ["images"], ["--version"]):
            _run(arguments, RunCase(binary=binary, trace=trace))
        assert [row.subcommand for row in _records(trace)] == [
            "other",
            "other",
            "other",
        ], "anything outside the vocabulary must collapse to 'other'"

    def test_scenario_suffix_is_recorded(self, tmp_path: Path) -> None:
        """Per-scenario grouping needs the suffix the scheduler exported."""
        trace = tmp_path / "t.jsonl"
        binary = _stand_in(tmp_path, "exit 0")
        _run(["exec", "abc"], RunCase(binary=binary, trace=trace, suffix="ci-9-2"))
        assert _records(trace)[0].scenario == "ci-9-2", (
            "the record must name the scenario the call came from"
        )

    def test_absent_trace_file_is_not_a_failure(self, tmp_path: Path) -> None:
        """A shim with no trace configured must still run the command."""
        binary = _stand_in(tmp_path, "exit 0")
        result = _run(["info"], RunCase(binary=binary, trace=None))
        assert result.returncode == 0, (
            "a call with tracing off must behave as if the shim were absent"
        )

    def test_elapsed_is_measured_in_whole_milliseconds(self, tmp_path: Path) -> None:
        """The duration decides whether the probe is worth removing."""
        trace = tmp_path / "t.jsonl"
        binary = _stand_in(tmp_path, "exit 0")
        _run(["mount", "abc"], RunCase(binary=binary, trace=trace))
        elapsed = _records(trace)[0].elapsed_ms
        assert elapsed is not None, "a sub-second clock must be available here"
        assert elapsed >= 0, "an elapsed time must not be negative"


class TestAppendFailure:
    """A trace that cannot be written must be reported, not swallowed.

    Without a report, an unwritable trace produces a run of successful
    scenarios and no trace at all, which the reduction can only read as "the
    trace was never armed" — the one reading that is wrong.
    """

    def _unwritable(self, tmp_path: Path) -> Path:
        """Return a trace path whose directory does not exist."""
        return tmp_path / "absent" / "t.jsonl"

    def test_unwritable_trace_is_reported_on_stderr(self, tmp_path: Path) -> None:
        """The failure must be visible in the log the run keeps."""
        binary = _stand_in(tmp_path, "exit 0")
        tmpdir = tmp_path / "markers"
        tmpdir.mkdir()
        result = _run(
            ["mount", "abc"],
            RunCase(binary=binary, trace=self._unwritable(tmp_path), tmpdir=tmpdir),
        )
        assert APPEND_FAILURE_NOTICE in result.stderr, (
            "an unwritable trace must be reported rather than swallowed"
        )

    def test_the_report_names_no_path_or_environment_value(
        self, tmp_path: Path
    ) -> None:
        """The diagnostic must not be the leak the trace exists to prevent."""
        binary = _stand_in(tmp_path, "exit 0")
        tmpdir = tmp_path / "markers"
        tmpdir.mkdir()
        result = _run(
            ["mount", "abc"],
            RunCase(binary=binary, trace=self._unwritable(tmp_path), tmpdir=tmpdir),
        )
        assert str(tmp_path) not in result.stderr, (
            "the report must not carry the trace path into the log"
        )

    def test_the_report_is_emitted_once_per_run(self, tmp_path: Path) -> None:
        """A line per call would be thousands of lines across a Molecule run."""
        binary = _stand_in(tmp_path, "exit 0")
        tmpdir = tmp_path / "markers"
        tmpdir.mkdir()
        case = RunCase(binary=binary, trace=self._unwritable(tmp_path), tmpdir=tmpdir)
        results = [_run(["mount", "abc"], case) for _ in range(3)]
        emitted = sum(APPEND_FAILURE_NOTICE in result.stderr for result in results)
        assert emitted == 1, (
            f"three calls must report the failure once, not {emitted} times"
        )

    def test_a_different_run_reports_its_own_failure(self, tmp_path: Path) -> None:
        """One run's marker must not silence the next run's diagnostic."""
        binary = _stand_in(tmp_path, "exit 0")
        tmpdir = tmp_path / "markers"
        tmpdir.mkdir()
        first = _run(
            ["mount", "abc"],
            RunCase(
                binary=binary,
                trace=tmp_path / "absent" / "t.jsonl",
                tmpdir=tmpdir,
            ),
        )
        second = _run(
            ["mount", "abc"],
            RunCase(
                binary=binary,
                trace=tmp_path / "also-absent" / "t.jsonl",
                tmpdir=tmpdir,
            ),
        )
        assert APPEND_FAILURE_NOTICE in first.stderr, "the first run must report"
        assert APPEND_FAILURE_NOTICE in second.stderr, (
            "a later run with its own trace file must report its own failure"
        )

    def test_an_unusable_marker_does_not_fail_the_wrapper(self, tmp_path: Path) -> None:
        """The marker is best effort: the child's status is the product.

        Both halves have to fail for this to reach the marker at all: the trace
        is unwritable, so the report is attempted, and the marker's own
        directory is unusable, so the report cannot be created. The wrapper
        must survive that with the child's exit status and no shell diagnostic
        escaping into the log.
        """
        binary = _stand_in(tmp_path, "exit 125")
        result = _run(
            ["mount", "abc"],
            RunCase(
                binary=binary,
                trace=self._unwritable(tmp_path),
                tmpdir=tmp_path / "absent-tmpdir",
            ),
        )
        assert result.returncode == 125, (
            "an unusable marker must not change the shim's exit status"
        )
        assert not result.stderr, (
            "a marker that cannot be written must not leak the shell's own "
            "diagnostic, which would name the path the trace exists to avoid"
        )
