"""Stand in for Lody's process tree under a small memory ceiling.

The supervisor starts a worker that holds 300 MiB, the worker starts a
launcher, the launcher runs the agent from the agent binaries directory, and
the agent starts a build that grows until the kernel picks a victim.
"""

import subprocess  # ruff: ignore[suspicious-subprocess-import] - starts itself.
import sys
import time
from pathlib import Path


def score() -> str:
    """Read this process's OOM score adjustment.

    Returns
    -------
    str
        The value as the kernel reports it.
    """
    return Path("/proc/self/oom_score_adj").read_text(encoding="ascii").strip()


def child(role: str, program: str = sys.executable) -> int:
    """Run the next process down the tree.

    Returns
    -------
    int
        Its exit status, negative for a signal.
    """
    # Only this program, with a role name of its own choosing.
    command = [program, __file__, role, *sys.argv[2:]]
    return subprocess.run(command, check=False).returncode  # ruff: ignore[subprocess-without-shell-equals-true]


def main(role: str) -> None:
    """Play one level of the tree."""
    if role == "daemon-runner":
        print(f"worker rc={child('worker')}", flush=True)
    elif role == "worker":
        held = bytearray(b"w") * (300 << 20)
        status = child("launcher")
        print(f"worker survived adj={score()} held={len(held) >> 20}", flush=True)
        print(f"launcher rc={status}", flush=True)
    elif role == "launcher":
        # The agent is a copy of the interpreter in the agent binaries directory.
        status = child("agent", sys.argv[2])
        print(f"launcher survived adj={score()}; agent rc={status}", flush=True)
    elif role == "agent":
        status = child("build")
        print(f"agent survived adj={score()}; build rc={status}", flush=True)
    else:
        # Give the helper a few passes to raise the tree before it grows.
        time.sleep(3)
        print(f"build growing adj={score()}", flush=True)
        blocks = [bytearray(b"b") * (8 << 20) for _ in range(64)]
        print(f"build SURVIVED {len(blocks)}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
