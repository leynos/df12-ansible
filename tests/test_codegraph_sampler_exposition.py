"""Prometheus text exposition and atomic publication for the sampler.

The collector attaches no sample timestamps, so these tests pin the two things
it relies on: that a file is replaced whole or not at all, and that no label
value outside a declared vocabulary can be rendered.

Run with::

    make test
"""

from __future__ import annotations

import dataclasses
import os
import re
import subprocess
import typing as typ

import pytest
from codegraph_telemetry_support import FakeJournalProcess, telemetry_module
from hypothesis import given
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    import pathlib

exposition = telemetry_module("codegraph_sampler", "exposition")

SAMPLE_LINE = re.compile(r'[a-z_]+(\{([a-z_]+="[^"\\\n]*",?)+\})? -?[0-9.e+-]+')


def test_a_labelled_counter_renders_every_declared_value() -> None:
    """A counter declares its whole vocabulary, so a zero is a real zero."""
    family = exposition.labelled(
        exposition.Meta("codegraph_engine_restarts_total", "counter", "Restarts."),
        "reason",
        {"automatic": 2, "other": 0},
    )

    lines = exposition.render([family]).splitlines()

    assert lines[:2] == [
        "# HELP codegraph_engine_restarts_total Restarts.",
        "# TYPE codegraph_engine_restarts_total counter",
    ], "the family is introduced by its help and type"
    assert lines[2:] == [
        'codegraph_engine_restarts_total{reason="automatic"} 2',
        'codegraph_engine_restarts_total{reason="other"} 0',
    ], "each declared label value must have a sample"


def test_a_family_without_samples_is_omitted_not_zeroed() -> None:
    """An unavailable measurement leaves no series behind."""
    empty = exposition.Family("codegraph_x", "gauge", "Unavailable.", ())

    assert exposition.render([empty]) == "\n", "no sample means no output"


def test_a_label_outside_its_vocabulary_cannot_be_rendered() -> None:
    """A path, PID or message cannot reach a label however it arrived."""
    sample = exposition.Sample(1, (("reason", "/home/owner/repo"),))
    family = exposition.Family(
        "codegraph_x_total",
        "counter",
        "X.",
        (sample,),
        {"reason": frozenset({"other"})},
    )

    with pytest.raises(ValueError, match="not in its vocabulary"):
        exposition.render([family])


def test_an_undeclared_label_name_cannot_be_rendered() -> None:
    """A label name the family never declared is refused as well."""
    sample = exposition.Sample(1, (("pid", "42"),))
    family = exposition.Family("codegraph_x", "gauge", "X.", (sample,))

    with pytest.raises(ValueError, match="not in its vocabulary"):
        exposition.render([family])


def test_a_counter_must_end_in_total() -> None:
    """Prometheus naming is enforced where the family is rendered."""
    family = exposition.gauge("codegraph_x", "X.", 1)
    bad = dataclasses.replace(family, kind="counter")
    with pytest.raises(ValueError, match="_total"):
        exposition.render([bad])


@pytest.mark.parametrize("value", [float("nan"), float("inf"), True])
def test_a_non_finite_sample_is_refused(value: float) -> None:
    """The text format has no safe spelling for these, so none is written."""
    with pytest.raises(ValueError, match="finite"):
        exposition.render([exposition.gauge("codegraph_x", "X.", value)])


def test_publish_replaces_the_file_atomically(tmp_path: pathlib.Path) -> None:
    """The collector sees the old file or the new one, never a mixture."""
    target = tmp_path / "codegraph.prom"
    target.write_text("old\n")

    exposition.publish(target, "new\n")

    assert target.read_text() == "new\n", "the new document replaces the old"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["codegraph.prom"], (
        "no temporary file may remain"
    )
    assert target.stat().st_mode & 0o777 == 0o644, (
        "the unprivileged exporter must be able to read the file"
    )


def test_a_failed_publication_leaves_the_old_file_and_no_temporary(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash mid-write cannot corrupt or hide the previous samples."""
    target = tmp_path / "codegraph.prom"
    target.write_text("old\n")

    def refuse(_descriptor: int) -> None:
        """Fail the sync as a full disk would."""
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", refuse)

    with pytest.raises(OSError, match="No space"):
        exposition.publish(target, "new\n")

    assert target.read_text() == "old\n", "the previous document survives"
    assert list(tmp_path.iterdir()) == [target], "the temporary file is removed"


def test_a_directory_sync_failure_after_the_rename_is_a_distinct_error(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new file is in place, and the error says durability is unconfirmed."""
    target = tmp_path / "codegraph.prom"
    target.write_text("old\n")

    def refuse(_directory: pathlib.Path) -> None:
        """Fail the directory sync after the rename."""
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(exposition, "_sync_directory", refuse)

    with pytest.raises(exposition.DurabilityUnconfirmedError):
        exposition.publish(target, "new\n")

    assert target.read_text() == "new\n", "the replacement had already happened"


def test_the_temporary_file_is_never_read_by_the_collector(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The collector reads ``*.prom``; the in-flight file must not match."""
    seen: list[str] = []
    real_replace = type(tmp_path).replace

    def spy(self: pathlib.Path, target: pathlib.Path) -> pathlib.Path:
        """Note the staged name before renaming it."""
        seen.append(self.name)
        return real_replace(self, target)

    monkeypatch.setattr(type(tmp_path), "replace", spy)

    exposition.publish(tmp_path / "codegraph.prom", "x 1\n")

    assert seen == [".codegraph.prom.tmp"], "the staging name is hidden"
    assert not seen[0].endswith(".prom"), "and does not match the glob"


@given(
    text=st.text(max_size=30),
    allowed=st.sets(st.text(max_size=10), min_size=1, max_size=5),
)
def test_only_vocabulary_values_ever_render(text: str, allowed: set[str]) -> None:
    """For any value, rendering succeeds exactly when it is in the vocabulary."""
    family = exposition.Family(
        "codegraph_x_total",
        "counter",
        "X.",
        (exposition.Sample(1, (("reason", text),)),),
        {"reason": frozenset(allowed)},
    )
    if text in allowed:
        rendered = exposition.render([family])
        lines = rendered.split("\n")
        assert len(lines) == 4, "an accepted sample is exactly one line"
        assert SAMPLE_LINE.fullmatch(lines[2]) or "\\" in lines[2], (
            "an accepted sample must be one well-formed line"
        )
    else:
        with pytest.raises(ValueError, match="vocabulary"):
            exposition.render([family])


def test_main_does_not_claim_the_old_file_survives_a_late_sync_failure(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """After the rename the diagnostic says the new file is in place."""
    cli = telemetry_module("codegraph_sampler", "cli")
    run = telemetry_module("codegraph_sampler", "run")

    def refuse(_directory: pathlib.Path) -> None:
        """Fail the directory sync after the rename."""
        raise OSError(5, "Input/output error")

    def runner(argv: list[str]) -> subprocess.CompletedProcess[str]:
        """Answer ``systemctl show`` with an inactive engine."""
        return subprocess.CompletedProcess(argv, 0, "ActiveState=inactive\n", "")

    host = run.Host(
        runner, lambda _argv: FakeJournalProcess(b""), lambda: 1.0, lambda: 1.0
    )
    monkeypatch.setattr(exposition, "_sync_directory", refuse)
    monkeypatch.setattr(cli, "system_host", lambda: host)
    textfile = tmp_path / "codegraph.prom"
    argv = [
        "--engine-unit",
        "codegraph-engine.service",
        "--liveness-unit",
        "codegraph-engine-liveness.service",
        "--state",
        str(tmp_path / "state.json"),
        "--textfile",
        str(textfile),
    ]

    assert cli.main(argv) == 1, "the run still fails"
    error = capsys.readouterr().err
    assert textfile.exists(), "the new file was already in place"
    assert "in place" in error, "the diagnostic says the new file is in place"
    assert "unchanged" not in error, "it must not claim the old file survives"
