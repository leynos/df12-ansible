"""Install a fake Lody executable for the ``agent_tools`` role tests.

The role invokes the CLI through the owner's Bun tree, so the harness writes
a small recorder to that path. It lives here rather than in the shared service
harness so each support module keeps a single responsibility and the harness
stays inside its module-line ceiling.
"""

from __future__ import annotations

import stat
import textwrap
import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path


def write_fake_lody(home_dir: Path, log_path: Path) -> Path:
    """Install a fake Lody executable that records its argument vector.

    Parameters
    ----------
    home_dir : Path
        Temporary home directory in which to install ``.bun/bin/lody``.
    log_path : Path
        JSON-lines file to which each invocation's arguments are appended.

    Returns
    -------
    Path
        Path of the executable fake.
    """
    executable = home_dir / ".bun/bin/lody"
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_text(
        textwrap.dedent(
            f'''\
            #!/usr/bin/env python3
            """Record calls to the fake Lody CLI."""


            import json
            import pathlib
            import sys

            LOG_PATH = pathlib.Path({str(log_path)!r})
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with LOG_PATH.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(sys.argv[1:]) + "\\n")
            '''
        ),
        encoding="utf-8",
    )
    executable.chmod(
        executable.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
    )
    return executable
