"""Start compiles through the adapter until told to stop.

The verifier runs this while the admission role moves between releases. Each
compile runs `/bin/true` as the compiler, so a failure means the adapter could
not be started or could not get the compile admitted.

Usage::

    compile_loop.py <adapter> <work-directory>
"""

from __future__ import annotations

import json
import subprocess  # ruff: ignore[suspicious-subprocess-import] - starts the installed adapter.
import sys
from pathlib import Path

LIMIT = 20_000


def main(argv: list[str]) -> int:
    """Compile until `<work-directory>/stop` exists and report the failures.

    Parameters
    ----------
    argv : list[str]
        Adapter path and a disposable work directory.

    Returns
    -------
    int
        Zero when at least one compile ran and none failed.
    """
    adapter, work = Path(argv[0]), Path(argv[1])
    compiles = 0
    failures: list[str] = []
    while compiles < LIMIT and not (work / "stop").exists():
        try:
            done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - the verifier's adapter.
                [adapter, "/bin/true"],
                check=False,
                stderr=subprocess.PIPE,
                text=True,
                timeout=600,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            failures.append(str(error))
        else:
            if done.returncode != 0:
                failures.append(f"exit {done.returncode}: {done.stderr.strip()}")
        compiles += 1
        # Ready means a compile was admitted. A load whose first compile fails
        # proves nothing about the move, so it stops there.
        if compiles == 1 and failures:
            print(json.dumps({"compiles": compiles, "failures": failures}))
            return 1
        (work / "ready.json").touch()
    # A load that ended by itself says nothing about what happened afterwards.
    if not (work / "stop").exists():
        failures.insert(0, f"reached the limit of {LIMIT} compiles before the stop")
    print(json.dumps({"compiles": compiles, "failures": failures[:20]}))
    return 0 if compiles and not failures else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
