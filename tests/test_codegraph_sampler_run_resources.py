"""A whole sampler run's resource sections: memory, watches and the Lody mount.

These check what an operator sees when each reading is healthy, absent or only
partly made: every missing measurement is an absent series and an explicit
section flag, never a false zero, and no path or account name becomes a label.

Run with::

    make test
"""

from __future__ import annotations

import re
import subprocess
import typing as typ

from codegraph_resources_support import (
    ACTIVE,
    ENGINE_USER,
    MOUNT_POINT,
    full_kernel,
    own_uid,
    parse_textfile,
    sample,
)
from codegraph_telemetry_support import (
    ENGINE_UNIT,
    LIVENESS_UNIT,
    STARTED,
    FakeJournalProcess,
    liveness_entry,
    systemd_entry,
    telemetry_module,
)

if typ.TYPE_CHECKING:
    import pathlib

    from syrupy.assertion import SnapshotAssertion

run = telemetry_module("codegraph_sampler", "run")

INACTIVE = "ActiveState=inactive\nNRestarts=0\nControlGroup=\n"


def _sample(
    tmp_path: pathlib.Path, show: str = ACTIVE, *, mount_point: str | None = MOUNT_POINT
) -> dict[str, float]:
    """Run the sampler once and parse its textfile.

    Returns
    -------
    dict[str, float]
        Each series keyed by name and labels.
    """
    return parse_textfile(sample(tmp_path, show, mount_point=mount_point))


def test_a_healthy_host_publishes_every_resource_series(tmp_path: pathlib.Path) -> None:
    """Memory, watches and the mount are measured and the run is complete."""
    metrics = _sample(tmp_path)

    assert metrics["codegraph_engine_memory_current_bytes"] == 1048576, "memory"
    assert metrics['codegraph_engine_memory_events_total{event="high"}'] == 3, "events"
    assert metrics["codegraph_inotify_user_watches"] == 7, "3 + 4 watches"
    assert metrics["codegraph_inotify_user_watches_limit"] == 8192, "the limit"
    assert metrics["codegraph_inotify_scan_complete"] == 1, "a full scan"
    assert metrics["codegraph_lody_storage_mounted"] == 1, "the mount is there"
    assert metrics["codegraph_telemetry_complete"] == 1, "every section was measured"
    for section in ("cgroup", "inotify", "storage"):
        assert (
            metrics[f'codegraph_telemetry_section_available{{section="{section}"}}']
            == 1
        ), f"{section} was measured"


def test_a_stopped_engine_has_no_memory_series_and_an_incomplete_run(
    tmp_path: pathlib.Path,
) -> None:
    """No cgroup is no measurement, not zero bytes."""
    metrics = _sample(tmp_path, INACTIVE)

    assert not [name for name in metrics if "memory" in name], "no memory series"
    assert metrics['codegraph_telemetry_section_available{section="cgroup"}'] == 0, (
        "the cgroup section says it was not measured"
    )
    assert metrics["codegraph_telemetry_complete"] == 0, "the run is incomplete"
    assert metrics["codegraph_inotify_user_watches"] == 7, "other sections still report"


def test_a_lost_mount_is_zero_but_a_missing_table_is_absent(
    tmp_path: pathlib.Path,
) -> None:
    """A mount table without the path says it is gone; no table says nothing."""
    metrics = _sample(tmp_path, mount_point="/home/other/.lody")

    assert metrics["codegraph_lody_storage_mounted"] == 0, "a measured absence is 0"
    assert metrics['codegraph_telemetry_section_available{section="storage"}'] == 1, (
        "the section was measured"
    )


def test_an_unreadable_mount_table_omits_the_series(tmp_path: pathlib.Path) -> None:
    """The mount gauge is absent, and the section flag is 0."""
    paths = full_kernel(tmp_path / "kernel")
    paths.mountinfo.unlink()
    options = run.Options(
        ENGINE_UNIT,
        LIVENESS_UNIT,
        tmp_path / "state.json",
        tmp_path / "codegraph.prom",
        None,
        ENGINE_USER,
        MOUNT_POINT,
    )
    clock = iter(range(1000, 2000))
    host = run.Host(
        lambda argv: subprocess.CompletedProcess(argv, 0, ACTIVE, ""),
        lambda _argv: FakeJournalProcess(b""),
        lambda: 1_000_000.0,
        lambda: float(next(clock)),
        paths,
        own_uid,
    )

    run.run(options, host)

    metrics = parse_textfile(tmp_path / "codegraph.prom")
    assert "codegraph_lody_storage_mounted" not in metrics, "no false lost mount"
    assert metrics['codegraph_telemetry_section_available{section="storage"}'] == 0, (
        "the section says it was not measured"
    )


def test_an_unconfigured_storage_section_is_not_listed(tmp_path: pathlib.Path) -> None:
    """Without shared storage the sampler does not call itself incomplete."""
    metrics = _sample(tmp_path, mount_point=None)

    assert 'codegraph_telemetry_section_available{section="storage"}' not in metrics, (
        "a section that is not configured has no flag"
    )
    assert metrics["codegraph_telemetry_complete"] == 1, (
        "and does not block completeness"
    )


def test_resource_labels_are_fixed_tokens_and_leak_no_path(
    tmp_path: pathlib.Path,
) -> None:
    """No label value is a path, an account or a number; no series names one."""
    _sample(tmp_path)

    text = (tmp_path / "codegraph.prom").read_text()
    labels = re.findall(r'="([^"]*)"', text)
    assert labels, "the document has labels"
    assert all(re.fullmatch(r"[a-z_]+", value) for value in labels), (
        "every label value is a lower-case token"
    )
    for leaked in (MOUNT_POINT, "/system.slice", "/sys/fs", "/proc"):
        assert leaked not in text, f"{leaked!r} must not appear"


def test_the_published_metric_contract_is_stable(
    tmp_path: pathlib.Path, snapshot: SnapshotAssertion
) -> None:
    """Metric names, types and label sets are pinned; values and times are not."""
    entries = [
        systemd_entry(STARTED, 1.0),
        liveness_entry("engine_probe", 2.0, outcome="healthy", history="ok"),
    ]

    text = sample(tmp_path, entries=entries).read_text()

    contract = [
        re.sub(r" [-0-9.e+]+$", "", line)
        for line in text.splitlines()
        if not line.startswith("# HELP")
    ]
    assert contract == snapshot, "the metric contract changed; update the ADR and docs"
