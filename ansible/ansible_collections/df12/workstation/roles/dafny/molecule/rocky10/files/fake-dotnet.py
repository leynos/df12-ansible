#!/usr/bin/env python3
"""Tiny dotnet stand-in for the Dafny role's Molecule scenario.

The Dafny role installs this script at ``/usr/bin/dotnet`` so its Molecule
scenarios can exercise the role without live NuGet access. It recognises the
pinned ``tool install --global dafny --version <version>`` and
``tool update --global dafny --version <version>`` invocations, appends the
matched arguments as a JSON line to the log named by the
``DAFNY_FAKE_DOTNET_LOG`` environment variable (default
``/tmp/fake-dotnet.jsonl``), and writes an executable
``~/.dotnet/tools/dafny`` shim that prints ``dafny <version>``. Any other
invocation is unsupported.

Examples
--------
    $ DAFNY_FAKE_DOTNET_LOG=/tmp/dotnet.jsonl \
        python fake-dotnet.py tool install --global dafny --version 4.11.0
"""

import json
import os
import stat
import sys
from pathlib import Path


def main() -> int:
    """Dispatch a fake ``dotnet`` invocation, logging and faking Dafny installs.

    Returns
    -------
    int
        ``0`` when *argv* is a supported Dafny global-tool install or update
        command (after logging it and writing the fake shim); ``2`` for any
        unsupported or incomplete invocation.
    """
    argv = sys.argv[1:]
    if _is_dafny_global_tool_install(argv) or _is_dafny_global_tool_update(argv):
        _log_command(argv)
        _install_fake_dafny(argv[-1])
        return 0

    print(f"unsupported fake dotnet invocation: {argv!r}", file=sys.stderr)
    return 2


def _is_dafny_global_tool_install(argv: list[str]) -> bool:
    """Return whether *argv* is a complete ``dotnet tool install --global dafny`` call."""
    return (
        len(argv) == 6
        and argv[:5] == ["tool", "install", "--global", "dafny", "--version"]
        and bool(argv[5])
    )


def _is_dafny_global_tool_update(argv: list[str]) -> bool:
    """Return whether *argv* is a complete ``dotnet tool update --global dafny`` call."""
    return (
        len(argv) == 6
        and argv[:5] == ["tool", "update", "--global", "dafny", "--version"]
        and bool(argv[5])
    )


def _log_command(argv: list[str]) -> None:
    """Append *argv* as a JSON line to the log named by ``DAFNY_FAKE_DOTNET_LOG``."""
    log_path = Path(os.environ.get("DAFNY_FAKE_DOTNET_LOG", "/tmp/fake-dotnet.jsonl"))
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"argv": argv}) + "\n")
    return


def _install_fake_dafny(version: str) -> None:
    """Write an executable ``~/.dotnet/tools/dafny`` shim reporting *version*."""
    tools_dir = Path.home() / ".dotnet" / "tools"
    dafny_path = tools_dir / "dafny"
    tools_dir.mkdir(parents=True, exist_ok=True)
    dafny_path.write_text(
        "#!/usr/bin/env sh\n"
        f"printf '%s\\n' 'dafny {version}'\n",
        encoding="utf-8",
    )
    dafny_path.chmod(dafny_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return


if __name__ == "__main__":
    raise SystemExit(main())
