"""Regression tests for the repository's Ruff DOC policy."""

import os
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RUFF_CONFIG = REPO_ROOT / "pyproject.toml"


def test_public_one_line_docstring_requires_return_documentation(
    tmp_path: Path,
) -> None:
    """Configured Ruff must reject undocumented public return values."""
    source = tmp_path / "public_api.py"
    source.write_text(
        '"""Temporary public API fixture."""\n\n\n'
        "def public_api(value: str) -> str:\n"
        '    """Return the supplied value."""\n'
        "    return value\n",
        encoding="utf-8",
    )
    uv = shutil.which("uv")
    assert uv is not None, "the repository test environment must provide uv"

    result = subprocess.run(
        [
            uv,
            "tool",
            "run",
            "--from",
            "ruff==0.16.4",
            "ruff",
            "check",
            "--output-format",
            "concise",
            "--config",
            str(RUFF_CONFIG),
            str(source),
        ],
        check=False,
        capture_output=True,
        cwd=REPO_ROOT,
        env=os.environ | {"FORCE_COLOR": "0", "NO_COLOR": "1"},
        text=True,
        timeout=30,
    )

    assert result.returncode == 1, (
        "Ruff must reject a public one-line docstring with undocumented return "
        f"values; stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    assert "docstring-missing-returns" in result.stdout, (
        "Ruff must report the configured missing-return diagnostic for the "
        "undocumented public return value; "
        f"stdout={result.stdout!r} stderr={result.stderr!r}"
    )
