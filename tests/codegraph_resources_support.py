"""A fake kernel tree for the sampler's resource measurements.

The cgroup, ``/proc`` and mount-table readers take their roots as arguments,
so the tests build the files they read under ``tmp_path`` instead of touching
the host. Directories created here are owned by the test user, which the watch
scan treats as the engine user through an injected UID lookup.
"""

from __future__ import annotations

import json
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import] - only builds a CompletedProcess for a fake runner.
import typing as typ

from codegraph_telemetry_support import (
    ENGINE_UNIT,
    LIVENESS_UNIT,
    Dynamic,
    FakeJournalProcess,
    telemetry_module,
)

if typ.TYPE_CHECKING:
    import pathlib

resources = telemetry_module("codegraph_sampler", "resources")
run = telemetry_module("codegraph_sampler", "run")

CONTROL_GROUP = "/system.slice/codegraph-engine.service"
ENGINE_USER = "codegraph"
MOUNT_POINT = "/home/owner/.lody"


def write_cgroup(
    root: pathlib.Path,
    *,
    files: dict[str, str] | None = None,
) -> pathlib.Path:
    """Create the engine's cgroup files under ``root``.

    Parameters
    ----------
    root : pathlib.Path
        The fake cgroup mount.
    files : dict[str, str] | None
        File name to text, replacing the defaults; an empty text removes the file.

    Returns
    -------
    pathlib.Path
        The cgroup directory.
    """
    directory = root / CONTROL_GROUP.lstrip("/")
    directory.mkdir(parents=True, exist_ok=True)
    contents = {
        "memory.current": "1048576\n",
        "memory.high": "max\n",
        "memory.max": "2147483648\n",
        "memory.swap.current": "4096\n",
        "memory.swap.max": "0\n",
        "memory.events": "low 0\nhigh 3\nmax 1\noom 0\noom_kill 0\noom_group_kill 0\n",
        **(files or {}),
    }
    for name, text in contents.items():
        if text:
            (directory / name).write_text(text)
    return directory


def write_inotify(
    proc: pathlib.Path, pid: int, watches: tuple[int, ...], limit: int = 8192
) -> None:
    """Create one process with one inotify descriptor per entry of ``watches``.

    Parameters
    ----------
    proc : pathlib.Path
        The fake ``/proc``.
    pid : int
        The process directory's name.
    watches : tuple[int, ...]
        The number of ``inotify wd:`` lines of each descriptor.
    limit : int
        The ``max_user_watches`` value to write.
    """
    process = proc / str(pid)
    (process / "fd").mkdir(parents=True, exist_ok=True)
    (process / "fdinfo").mkdir(parents=True, exist_ok=True)
    for index, count in enumerate(watches, start=3):
        link = process / "fd" / str(index)
        if not link.is_symlink():
            link.symlink_to("anon_inode:inotify")
        lines = ["pos:\t0", "flags:\t02004000"] + [
            f"inotify wd:{n} ino:{n} sdev:800001 mask:fc6 ignored_mask:0"
            for n in range(count)
        ]
        (process / "fdinfo" / str(index)).write_text("\n".join(lines) + "\n")
    limit_file = proc / "sys/fs/inotify/max_user_watches"
    limit_file.parent.mkdir(parents=True, exist_ok=True)
    limit_file.write_text(f"{limit}\n")


def write_mountinfo(path: pathlib.Path, *mount_points: str) -> None:
    """Write a mount table naming ``mount_points``."""
    lines = [
        f"{n} 1 8:1 / {point.replace(' ', chr(92) + '040')} rw - ext4 /dev/sda rw"
        for n, point in enumerate(mount_points, start=20)
    ]
    path.write_text("\n".join(lines) + "\n")


def own_uid(_name: str) -> int:
    """Resolve every account to the test user.

    Returns
    -------
    int
        The UID the fake ``/proc`` directories belong to.
    """
    return os.getuid()


def full_kernel(root: pathlib.Path) -> Dynamic:
    """Create a healthy kernel tree and return the paths that read it.

    Returns
    -------
    Dynamic
        A ``resources.Paths`` over ``root``.
    """
    write_cgroup(root / "cgroup")
    write_inotify(root / "proc", 100, (3, 4))
    mountinfo = root / "mountinfo"
    write_mountinfo(mountinfo, "/", MOUNT_POINT)
    return resources.Paths(root / "proc", root / "cgroup", mountinfo)


ACTIVE = f"ActiveState=active\nNRestarts=0\nControlGroup={CONTROL_GROUP}\n"


def parse_textfile(textfile: pathlib.Path) -> dict[str, float]:
    """Parse sample lines into ``series -> value``.

    Returns
    -------
    dict[str, float]
        The published series keyed by name and labels.
    """
    return {
        line.rsplit(" ", 1)[0]: float(line.rsplit(" ", 1)[1])
        for line in textfile.read_text().splitlines()
        if line and not line.startswith("#")
    }


def sample(
    root: pathlib.Path,
    show: str = ACTIVE,
    *,
    mount_point: str | None = MOUNT_POINT,
    entries: list[dict[str, object]] | None = None,
) -> pathlib.Path:
    """Run the sampler once over a healthy fake kernel.

    Parameters
    ----------
    root : pathlib.Path
        A temporary directory for the kernel tree, the state and the textfile.
    show : str
        What every ``systemctl show`` answers.
    mount_point : str | None
        The Lody mount point to observe, or ``None`` to leave it out.
    entries : list[dict[str, object]] | None
        Journal entries the fake ``journalctl`` serves; none by default.

    Returns
    -------
    pathlib.Path
        The published textfile.
    """
    paths = full_kernel(root / "kernel")
    options = run.Options(
        ENGINE_UNIT,
        LIVENESS_UNIT,
        root / "state.json",
        root / "codegraph.prom",
        owner_uid="1500",
        engine_user=ENGINE_USER,
        lody_mount_point=mount_point,
    )
    clock = iter(range(1000, 2000))
    payload = b"".join(json.dumps(e).encode() + b"\n" for e in entries or [])
    host = run.Host(
        lambda argv: subprocess.CompletedProcess(argv, 0, show, ""),
        lambda _argv: FakeJournalProcess(payload),
        lambda: 1_000_000.0,
        lambda: float(next(clock)),
        paths,
        own_uid,
    )
    run.run(options, host)
    return root / "codegraph.prom"
