"""A stand-in ``uv`` for exercising the lody_diagnostics role without a network.

The role installs sysdoctor with ``uv tool install`` and decides whether to
install from the receipt uv leaves behind. The stand-in finds the home beside
itself, because the harness does not export one. It reproduces the two
behaviours the role relies on: ``tool dir`` names the tool directory, and a
successful ``tool install`` writes the receipt, the tool's scripts and the
console-script links (replacing whatever file sat there, as ``--force`` does),
while a failed one changes nothing. Creating ``~/.fake-uv-fail`` makes the next
install fail before it touches the host.

Whether the real uv does the same is what the Molecule scenario verifies.
"""

from __future__ import annotations

import stat
import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

# The modules this repository used to install beside the launchers. The role
# holds the same set so that it can retire them; the list is written out here,
# not derived from the role, so that editing one side alone fails the test.
FORMER_MODULES: typ.Final = frozenset({
    "sysdoctor_activity.py",
    "sysdoctor_agents.py",
    "sysdoctor_buildlimits.py",
    "sysdoctor_buildlimits_collect.py",
    "sysdoctor_buildlimits_probe.py",
    "sysdoctor_buildlimits_snapshot.py",
    "sysdoctor_cargo_snapshot.py",
    "sysdoctor_cargo_validation.py",
    "sysdoctor_claude.py",
    "sysdoctor_command.py",
    "sysdoctor_companions.py",
    "sysdoctor_dashboard.py",
    "sysdoctor_host.py",
    "sysdoctor_lody.py",
    "sysdoctor_lody_archive.py",
    "sysdoctor_lody_logs.py",
    "sysdoctor_lody_worker.py",
    "sysdoctor_mold.py",
    "sysdoctor_procfs.py",
    "sysdoctor_rows.py",
    "sysdoctor_transcripts.py",
    "sysdoctor_units.py",
})

FAKE_UV = """#!/bin/sh
home="$(cd "$(dirname "$0")/../.." && pwd)"
tools="$home/.local/share/uv/tools"
if [ "$1 $2" = "tool dir" ]; then
    echo "$tools"
    exit 0
fi
if [ "$1 $2" != "tool install" ]; then
    echo "unexpected uv invocation: $*" >&2
    exit 2
fi
for requirement; do :; done
echo "$requirement" >> "$home/.fake-uv-calls"
if [ -e "$home/.fake-uv-fail" ]; then
    echo "error: failed to fetch $requirement" >&2
    exit 1
fi
rev="${requirement##*@}"
repository="${requirement#* @ git+}"
repository="${repository%@*}"
mkdir -p "$tools/sysdoctor/bin"
{
    echo "[tool]"
    echo "requirements = [{ name = \\"sysdoctor\\", git = \\"$repository?rev=$rev\\" }]"
    echo 'python = "3.14"'
} > "$tools/sysdoctor/uv-receipt.toml"
for name in sysdoctor sysdoctor-buildlimits sysdoctor-cargo-cache; do
    printf '#!/bin/sh\\necho "usage: %s"\\n' "$name" > "$tools/sysdoctor/bin/$name"
    chmod 755 "$tools/sysdoctor/bin/$name"
    ln -sfn "$tools/sysdoctor/bin/$name" "$UV_TOOL_BIN_DIR/$name"
done
"""


def plant_fake_uv(bin_dir: Path) -> Path:
    """Write the stand-in ``uv`` into *bin_dir*, where the role looks for it.

    Parameters
    ----------
    bin_dir : Path
        The private home's ``.local/bin`` directory; created when absent.

    Returns
    -------
    Path
        The executable stand-in.
    """
    bin_dir.mkdir(parents=True, exist_ok=True)
    uv = bin_dir / "uv"
    uv.write_text(FAKE_UV, encoding="utf-8")
    uv.chmod(uv.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return uv
