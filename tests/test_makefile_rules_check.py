"""The ``rules-check`` target's handling of a configurable promtool directory.

Run with::

    make test
"""

from __future__ import annotations

import shlex
import subprocess
import typing as typ

from conftest import REPO_ROOT

if typ.TYPE_CHECKING:
    import pathlib


def test_a_promtool_directory_with_spaces_reaches_the_installer_as_one_argument(
    tmp_path: pathlib.Path,
) -> None:
    """``PROMTOOL_DIR`` is quoted, so an override containing spaces still works."""
    directory = str(tmp_path / "promtool cache")
    result = subprocess.run(
        ["make", "-n", "rules-check", f"PROMTOOL_DIR={directory}"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )

    recipe = next(
        line for line in result.stdout.splitlines() if "ensure_promtool.py" in line
    )
    # The recipe is one shell command; the installer sees what the shell splits.
    inner = recipe.split("$(", 1)[1].rsplit(")", 1)[0]
    argv = shlex.split(inner)
    assert argv[argv.index("--directory") + 1] == directory, (
        "the directory must be a single argument"
    )
