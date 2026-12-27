"""The script that reads rustup's self-update mode keeps its exit contract.

The role feeds it to the managed host's ``python3``, so these tests run it with
the interpreter isolated from installed packages (``-I -S``).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from rust_cleanup_role_support import ROLE

_SCRIPT = ROLE / "files/read_auto_self_update.py"


def _read(settings: Path, *words: str) -> subprocess.CompletedProcess[str]:
    """Run the script on ``settings``, as the role does, on standard input."""
    arguments = words or ("-",)
    return subprocess.run(
        [sys.executable, "-I", "-S", *arguments, str(settings)],
        input=_SCRIPT.read_text(encoding="utf-8"),
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("text", "mode"),
    [
        (None, "enable"),
        ('version = "12"\n', "enable"),
        ('auto_self_update = "enable"\n', "enable"),
        ('auto_self_update = "disable"\n', "disable"),
        ('auto_self_update = "check-only"\n', "check-only"),
    ],
    ids=["no-file", "unset", "enable", "disable", "check-only"],
)
def test_the_mode_is_printed(tmp_path: Path, text: str | None, mode: str) -> None:
    """Every valid mode, and the default where rustup has stored none.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory.
    text : str or None
        The settings file, or None for no file.
    mode : str
        The mode expected on standard output.
    """
    settings = tmp_path / "settings.toml"
    if text is not None:
        settings.write_text(text, encoding="utf-8")

    result = _read(settings)

    assert (result.returncode, result.stdout, result.stderr) == (0, f"{mode}\n", ""), (
        "the wrong mode was printed"
    )


def _refused(settings: Path) -> str:
    """Require status 1, one line naming the file and no output; return it."""
    result = _read(settings)
    assert (result.returncode, result.stdout) == (1, ""), result.stderr
    assert result.stderr.startswith(f"cannot read {settings}: "), result.stderr
    assert result.stderr.count("\n") == 1, result.stderr
    return result.stderr


@pytest.mark.parametrize(
    "text",
    ["auto_self_update = check-only\n", 'auto_self_update = "sometimes"\n'],
    ids=["not-toml", "unknown-mode"],
)
def test_a_file_without_a_mode_to_take_is_refused(tmp_path: Path, text: str) -> None:
    """Neither a broken file nor an unknown mode is guessed at.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory.
    text : str
        The settings file.
    """
    settings = tmp_path / "settings.toml"
    settings.write_text(text, encoding="utf-8")

    _refused(settings)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file without permission")
def test_an_unreadable_file_is_refused(tmp_path: Path) -> None:
    """A file that cannot be opened is not taken for an unset mode.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory.
    """
    settings = tmp_path / "settings.toml"
    settings.write_text('auto_self_update = "disable"\n', encoding="utf-8")
    settings.chmod(0)

    assert "Permission denied" in _refused(settings), "the reason is not given"


def test_a_python_without_tomllib_is_refused_by_name(tmp_path: Path) -> None:
    """A host older than Python 3.11 is told what is needed, not shown a trace.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory, holding no settings file.
    """
    # A None entry makes the import fail as it does before Python 3.11.
    older = (
        "import runpy, sys\nsys.modules['tomllib'] = None\n"
        f"runpy.run_path({str(_SCRIPT)!r}, run_name='__main__')"
    )

    result = _read(tmp_path / "settings.toml", "-c", older)

    assert result.returncode == 1, result.stderr
    assert result.stderr.startswith(
        "rust_cleanup_lease_cargo needs python3 3.11 or newer"
    ), result.stderr
    assert "Traceback" not in result.stderr, result.stderr
