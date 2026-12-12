"""Take version readings from the environment a gate command ran inside.

A version banner is only evidence when it comes from the environment under
test. Asking the runner's ``PATH`` answers a different question, so every
reading here is produced by running the program where the probe itself is
running — and a probe always runs inside a locked project, which is what makes
the answers describe the commands a scenario recipe would launch.

Resolving a path and running nothing would leave the versions of most of the
set unrecorded, so each named program is launched for its own banner rather
than merely located. The path and the banner are kept as separate readings
because they fail differently: a path that resolves into the wrong environment
is a fault the banner then makes visible, and a banner that contradicts the
resolution would be invisible if the path were the only reading.

Nothing here raises on a misbehaving tool. A program that is absent, or a
command that exits non-zero, is recorded with what was observed and no more,
so a single broken binary cannot remove the whole environment description from
a run's evidence. That is deliberate: the probe is what a reader consults when
they already suspect the environment, so it has to survive the fault it is
being asked about.

Recorded output is text, never terminal control. Molecule colourizes its
version banner, and a reading is pasted into commit messages and issue
reports, so the escape sequences are stripped on the way in rather than left
for every consumer to handle.
"""

from __future__ import annotations

import re
import shutil

# ruff: ignore[suspicious-subprocess-import] - an evidence tool has to run the
# commands whose versions it reports; the argument vectors are ours, never a
# caller's, and no shell is involved.
import subprocess
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "ANSI_ESCAPE",
    "VERSION_TIMEOUT_SECONDS",
    "first_line",
    "program_readings",
    "version_command",
]

# Molecule colourizes its version banner, and a captured reading is pasted
# into commit messages and issue reports. Stripping the escapes here keeps the
# recorded evidence text rather than terminal control.
ANSI_ESCAPE: typ.Final = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# How long one version command may take before it is recorded as a failure.
VERSION_TIMEOUT_SECONDS: typ.Final = 60


def first_line(text: str) -> str:
    """Return the first non-empty, uncoloured line of command output.

    Returns
    -------
    str
        That line, or the empty string when the stream held nothing readable.
    """
    for line in text.splitlines():
        stripped = ANSI_ESCAPE.sub("", line).strip()
        if stripped:
            return stripped
    return ""


def version_command(argv: cabc.Sequence[str]) -> dict[str, typ.Any]:
    """Run one ``--version`` command and keep what it said.

    A gate command's own answer is the strongest evidence available, because
    it cannot drift from the command itself. It is still only corroboration:
    the process running it is the locked environment, so a failure to execute
    is recorded rather than raised, and the probe remains usable on a host
    where one tool in the set is misbehaving.

    Parameters
    ----------
    argv
        The command to run, usually ``<program> --version``.

    Returns
    -------
    dict[str, Any]
        The command, its exit status, and the first line of each stream.
    """
    try:
        # ruff: ignore[subprocess-without-shell-equals-true] - the argument
        # vector is the caller's own program and flags, never interpolated
        # text, so there is nothing for a shell to expand.
        completed = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            timeout=VERSION_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return {"argv": list(argv), "status": None, "error": str(error)}
    return {
        "argv": list(argv),
        "status": completed.returncode,
        "stdout": first_line(completed.stdout),
        "stderr": first_line(completed.stderr),
    }


def program_readings(programs: cabc.Sequence[str]) -> list[dict[str, typ.Any]]:
    """Resolve each named program and run the version command it answers.

    A path alone answers "is this program reachable from here", which is not
    the question the printed versions have to answer. A gate command's own
    banner is the strongest evidence available because it cannot drift from the
    command itself, so each program is launched with ``--version`` rather than
    merely located. Recording the path beside the banner keeps the two readings
    separable: a path that resolves to the wrong environment and a banner that
    contradicts the resolution are different faults.

    A program that is absent, or that exits non-zero, is recorded with no
    banner rather than raised on. The probe has to stay usable on a host where
    one tool in the set is misbehaving, otherwise a single absent binary would
    remove the whole environment description from the run's evidence.

    Parameters
    ----------
    programs
        The executable names to resolve and interrogate.

    Returns
    -------
    list[dict[str, Any]]
        One reading per program, in the order given, each naming the program,
        its resolved path when it has one, and its version banner.
    """
    readings: list[dict[str, typ.Any]] = []
    for program in programs:
        path = shutil.which(program)
        reading: dict[str, typ.Any] = {"program": program, "path": path}
        if path is not None:
            reading["version"] = version_command([path, "--version"])
        readings.append(reading)
    return readings
