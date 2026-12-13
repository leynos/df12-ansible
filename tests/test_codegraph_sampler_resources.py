"""The sampler's memory, inotify watch and storage mount measurements.

Each reader takes its kernel root as an argument, so these tests build the
files it reads. They pin what an operator relies on: an unlimited limit is not
a zero, a stopped engine has no memory series, a watch count that could not be
read in full says so, and a mount table that cannot be read is never reported
as a lost mount.

Run with::

    make test
"""

from __future__ import annotations

import os
import typing as typ

import pytest
from codegraph_resources_support import (
    CONTROL_GROUP,
    MOUNT_POINT,
    own_uid,
    write_cgroup,
    write_inotify,
    write_mountinfo,
)
from codegraph_telemetry_support import telemetry_module

if typ.TYPE_CHECKING:
    import pathlib

cgroup_memory = telemetry_module("codegraph_sampler", "cgroup_memory")
inotify_watches = telemetry_module("codegraph_sampler", "inotify_watches")
storage_mount = telemetry_module("codegraph_sampler", "storage_mount")
resource_metrics = telemetry_module("codegraph_sampler", "resource_metrics")
resources = telemetry_module("codegraph_sampler", "resources")


def _clock() -> float:
    """Return a clock that never reaches the scan's deadline.

    Returns
    -------
    float
        A constant.
    """
    return 0.0


def test_memory_is_read_with_unlimited_limits_kept_distinct_from_zero(
    tmp_path: pathlib.Path,
) -> None:
    """``max`` is unlimited (``None``), and a zero limit stays zero."""
    directory = write_cgroup(tmp_path)

    memory = cgroup_memory.read(directory)

    assert memory.current == 1048576, "memory.current is read"
    assert memory.swap_current == 4096, "swap usage is read"
    assert dict(memory.limits) == {"high": None, "max": 2147483648, "swap_max": 0}, (
        "high is unlimited, max is a size and swap_max is a real zero"
    )
    assert set(memory.events) == set(cgroup_memory.EVENT_NAMES), (
        "only the fixed event names are kept"
    )
    assert memory.events["high"] == 3, "the kernel's counts are read"


def test_a_cgroup_without_memory_current_is_unavailable(tmp_path: pathlib.Path) -> None:
    """A stopped engine has no cgroup, so it has no reading to report."""
    assert cgroup_memory.read(tmp_path / "absent") is None, "no directory, no reading"
    directory = write_cgroup(tmp_path, files={"memory.current": ""})
    (directory / "memory.current").unlink(missing_ok=True)
    assert cgroup_memory.read(directory) is None, "no memory.current, no reading"


def test_an_unreadable_swap_file_omits_only_its_own_series(
    tmp_path: pathlib.Path,
) -> None:
    """Swap accounting may be off; the rest of the reading stands."""
    directory = write_cgroup(tmp_path)
    (directory / "memory.swap.current").unlink()
    (directory / "memory.swap.max").unlink()

    memory = cgroup_memory.read(directory)

    assert memory.swap_current is None, "swap usage is unavailable, not zero"
    assert "swap_max" not in memory.limits, "an absent limit is not reported"
    assert memory.current == 1048576, "memory.current is unaffected"


@pytest.mark.parametrize(
    "control_group",
    [None, "", "relative/path", "/", "/system.slice/../../etc", "/a/./b"],
)
def test_a_control_group_that_could_leave_the_mount_is_refused(
    tmp_path: pathlib.Path, control_group: str | None
) -> None:
    """Only a plain absolute path beneath the cgroup mount is resolved."""
    assert cgroup_memory.resolve(tmp_path, control_group) is None, (
        "traversal and empty values resolve to nothing"
    )


def test_a_plain_control_group_resolves_beneath_the_mount(
    tmp_path: pathlib.Path,
) -> None:
    """The engine's own cgroup path resolves under the mount."""
    assert cgroup_memory.resolve(tmp_path, CONTROL_GROUP) == (
        tmp_path / "system.slice" / "codegraph-engine.service"
    ), "the resolved directory sits under the mount"


def test_memory_families_never_zero_an_unset_limit(tmp_path: pathlib.Path) -> None:
    """An unlimited limit has ``limit_set`` 0 and no byte value."""
    memory = cgroup_memory.read(write_cgroup(tmp_path))

    by_name = {
        family.name: family for family in resource_metrics.memory_families(memory)
    }

    sizes = {
        dict(s.labels)["limit"]
        for s in by_name["codegraph_engine_memory_limit_bytes"].samples
    }
    flags = {
        dict(s.labels)["limit"]: s.value
        for s in by_name["codegraph_engine_memory_limit_set"].samples
    }
    assert sizes == {"max", "swap_max"}, "the unlimited high limit has no byte series"
    assert flags == {"high": 0, "max": 1, "swap_max": 1}, "set-ness is explicit"


def test_memory_families_are_absent_without_a_reading() -> None:
    """No reading, no series."""
    assert resource_metrics.memory_families(None) == [], "nothing is invented"


def test_watches_are_counted_across_descriptors_and_processes(
    tmp_path: pathlib.Path,
) -> None:
    """Every ``inotify wd:`` line of every inotify descriptor counts once."""
    write_inotify(tmp_path, 100, (3, 4))
    write_inotify(tmp_path, 200, (5,), limit=9000)

    reading = inotify_watches.read(tmp_path, os.getuid(), _clock)

    assert reading == inotify_watches.Reading(12, 9000, is_complete=True), (
        "twelve watches against the limit, fully scanned"
    )


def test_a_descriptor_that_is_not_inotify_is_not_read(tmp_path: pathlib.Path) -> None:
    """Only ``anon_inode:inotify`` descriptors contribute."""
    write_inotify(tmp_path, 100, (2,))
    other = tmp_path / "100" / "fd" / "9"
    other.symlink_to("anon_inode:[eventpoll]")
    (tmp_path / "100" / "fdinfo" / "9").write_text("inotify wd:1 ino:1\n" * 50)

    reading = inotify_watches.read(tmp_path, os.getuid(), _clock)

    assert reading.watches == 2, "an epoll descriptor's fdinfo is ignored"


def test_a_process_of_another_user_is_not_counted(tmp_path: pathlib.Path) -> None:
    """Watches are charged per UID, so only the engine user's count."""
    write_inotify(tmp_path, 100, (7,))

    reading = inotify_watches.read(tmp_path, os.getuid() + 1, _clock)

    assert reading.watches == 0, "another UID's processes are skipped"
    assert reading.is_complete, "skipping by owner is not a gap"


def test_an_unreadable_descriptor_makes_the_count_a_lower_bound(
    tmp_path: pathlib.Path,
) -> None:
    """A descriptor the scan cannot read leaves the count incomplete."""
    write_inotify(tmp_path, 100, (3,))
    (tmp_path / "100" / "fdinfo" / "3").unlink()
    (tmp_path / "100" / "fdinfo" / "3").mkdir()  # reading a directory raises OSError

    reading = inotify_watches.read(tmp_path, os.getuid(), _clock)

    assert not reading.is_complete, "an unreadable descriptor is a gap, not a zero"


def test_a_vanished_descriptor_is_a_race_not_a_gap(tmp_path: pathlib.Path) -> None:
    """A descriptor that disappears mid-scan does not make the scan incomplete."""
    write_inotify(tmp_path, 100, (3,))
    (tmp_path / "100" / "fdinfo" / "3").unlink()

    reading = inotify_watches.read(tmp_path, os.getuid(), _clock)

    assert reading.is_complete, "a descriptor that closed is not an error"


def test_a_scan_past_its_deadline_is_incomplete(tmp_path: pathlib.Path) -> None:
    """The scan stops at its time bound and says so."""
    write_inotify(tmp_path, 100, (3, 3))
    ticks = iter(range(0, 1000, 50))

    reading = inotify_watches.read(tmp_path, os.getuid(), lambda: float(next(ticks)))

    assert not reading.is_complete, "a scan cut short is reported as incomplete"


def test_an_unreadable_limit_makes_the_watch_count_unavailable(
    tmp_path: pathlib.Path,
) -> None:
    """Without the limit the count has nothing to be compared to."""
    assert inotify_watches.read(tmp_path, os.getuid(), _clock) is None, (
        "no max_user_watches, no reading"
    )


def test_watch_families_report_completeness(tmp_path: pathlib.Path) -> None:
    """The gauges carry the count, its limit and whether it is a lower bound."""
    write_inotify(tmp_path, 100, (4,))
    reading = inotify_watches.read(tmp_path, own_uid(""), _clock)

    values = {
        f.name: f.samples[0].value for f in resource_metrics.inotify_families(reading)
    }

    assert values == {
        "codegraph_inotify_user_watches": 4,
        "codegraph_inotify_user_watches_limit": 8192,
        "codegraph_inotify_scan_complete": 1,
    }, "the three watch gauges"


def test_a_mount_point_is_found_with_its_escapes_decoded(
    tmp_path: pathlib.Path,
) -> None:
    r"""A path with a space is written as ``\040`` in the mount table."""
    table = tmp_path / "mountinfo"
    write_mountinfo(table, "/", "/home/some owner/.lody")

    assert storage_mount.read(table, "/home/some owner/.lody") is True, "decoded match"
    assert storage_mount.read(table, MOUNT_POINT) is False, "an absent mount is False"


def test_an_unreadable_or_empty_mount_table_is_not_a_lost_mount(
    tmp_path: pathlib.Path,
) -> None:
    """Silence about the table is unavailable, never a false lost mount."""
    empty = tmp_path / "empty"
    empty.write_text("")

    assert storage_mount.read(tmp_path / "missing", MOUNT_POINT) is None, "unreadable"
    assert storage_mount.read(empty, MOUNT_POINT) is None, "empty"


def test_measure_leaves_unconfigured_readings_out(tmp_path: pathlib.Path) -> None:
    """With no engine user and no mount point only memory is measured."""
    paths = resources.Paths(tmp_path / "proc", tmp_path / "cgroup", tmp_path / "mi")

    readings = resources.measure(resources.Targets(), None, paths, (_clock, own_uid))

    assert tuple(readings) == (None, None, None), "nothing configured, nothing read"
