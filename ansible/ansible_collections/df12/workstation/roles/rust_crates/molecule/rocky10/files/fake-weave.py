#!/usr/bin/env python3
"""Model Weave's read-only probes for the ``rust_crates`` Molecule scenario.

The role verifies the installed executables after a Cargo install, so the
scenario needs binaries that answer ``--version`` and ``weave check
--help``. The reported version comes from a ``.version`` sidecar beside the
executable, which the fake Cargo rewrites when it installs a crate. This
fixture does not merge files or establish that upstream Weave is safe.
"""

import sys
from pathlib import Path


def main() -> int:
    """Report the pinned fixture version or reject unsupported operations.

    Returns
    -------
    int
        Zero for supported probes, two for all other invocations or an
        unreadable version sidecar.
    """
    name = Path(sys.argv[0]).name
    sidecar = Path(__file__).with_suffix(".version")
    try:
        version = sidecar.read_text(encoding="utf-8").strip()
    except OSError:
        return 2
    match name, sys.argv[1:]:
        case ("weave" | "weave-driver"), ["--version"]:
            print(f"{name} {version}")
            return 0
        case "weave", ["check", "--help"] if version == "0.7.1":
            print("Usage: weave check [OPTIONS] (fixture)")
            return 0
        case _:
            return 2


if __name__ == "__main__":
    raise SystemExit(main())
