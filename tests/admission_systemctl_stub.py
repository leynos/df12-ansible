"""A systemctl stand-in for role tests that do not exercise unit state.

The stub answers only the archive-unit probes and the manager probe; everything
else delegates to the real client. That keeps descriptor and credential tests
independent of whether the test host runs a user manager.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

DELEGATING_SYSTEMCTL = """#!/usr/bin/env python3
import os
import subprocess
import sys

arguments = sys.argv[1:]
if "is-system-running" in arguments:
    print("running")
    raise SystemExit(0)
if "daemon-reload" in arguments:
    raise SystemExit(0)
ARCHIVE_UNITS = (
    "buildlimits-outcome-archive.timer",
    "buildlimits-outcome-archive.service",
)
if any(unit in arguments for unit in ARCHIVE_UNITS):
    if "--property=NeedDaemonReload" in arguments:
        print("no\\n\\nno")
        raise SystemExit(0)
    if "is-enabled" in arguments:
        print("not-found")
        raise SystemExit(4)
    print("inactive")
    raise SystemExit(4)
raise SystemExit(subprocess.call(["/usr/bin/systemctl", *arguments]))
"""


def write_delegating_systemctl(root: Path) -> Path:
    """Write a stand-in systemctl that answers only the archive probes.

    Returns
    -------
    Path
        The directory to prepend to PATH.
    """
    bin_dir = root / "systemctl-bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "systemctl"
    stub.write_text(DELEGATING_SYSTEMCTL, encoding="utf-8")
    stub.chmod(0o755)
    return bin_dir
