"""The scan that keeps an install while a process still runs from it."""

from __future__ import annotations

import os
import subprocess
import sys
import typing as typ

from ansible_collections.df12.buildlimits.plugins.module_utils import (
    release_processes as processes,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


def test_a_running_script_keeps_its_release_in_use(tmp_path: Path) -> None:
    """A process started from a release's interpreter is found, then is not."""
    release = tmp_path / "releases/one"
    (release / "bin").mkdir(parents=True)
    interpreter = release / "bin/python"
    interpreter.symlink_to(sys.executable)
    in_use = processes.scanner()
    with subprocess.Popen(
        [interpreter, "-c", "print(flush=True); input()"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as child:
        try:
            assert child.stdout is not None, "the child reports when it has started"
            child.stdout.readline()
            assert in_use(release), "the command line names the release"
            assert not in_use(tmp_path / "releases/two"), "another release is free"
        finally:
            child.communicate(b"\n")
    assert not in_use(release), "an exited process uses nothing"


def test_another_users_processes_are_ignored(tmp_path: Path) -> None:
    """Only the admission user's processes can run from its home."""
    proc = tmp_path / "proc"
    (proc / "123").mkdir(parents=True)
    (proc / "123/cmdline").write_bytes(os.fsencode(f"{tmp_path}/releases/one/bin/x"))
    release = tmp_path / "releases/one"

    assert processes.scanner(proc=proc)(release), "this user's process counts"
    assert not processes.scanner(uid=os.getuid() + 1, proc=proc)(release), "not ours"
