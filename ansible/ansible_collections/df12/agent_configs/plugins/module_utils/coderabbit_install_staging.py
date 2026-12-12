"""Executable staging for CodeRabbit CLI verification.

Verification must run on the filesystem where the binary will live: an archive
may omit executable mode bits, and a temporary directory may be mounted
``noexec``. This adapter copies the extracted binary to a unique executable
path inside the install directory and removes it afterwards. It returns cleanup
notes instead of printing, so the installer orchestration boundary owns
operator output.

Public API
----------
stage_verified_binary(binary_path: Path, bin_dir: Path) -> Path
    Copy an extracted binary to an executable staging path under *bin_dir*.
cleanup_staging(staging_path: Path) -> str | None
    Remove a staging path, returning a note when removal fails.

Examples
--------
>>> cleanup_staging(Path("/tmp/does-not-exist"))  # doctest: +SKIP
None
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path


def stage_verified_binary(binary_path: Path, bin_dir: Path) -> Path:
    """Copy *binary_path* into an executable staging path under *bin_dir*.

    Parameters
    ----------
    binary_path
        Path to the extracted CodeRabbit binary.
    bin_dir
        Install directory that will receive the published binary.

    Returns
    -------
    Path
        Executable staging path inside *bin_dir*, which the caller removes.

    Raises
    ------
    OSError
        Raised when the staging copy cannot be created or made executable; the
        partial copy is removed before the error propagates.
    """
    with tempfile.NamedTemporaryFile(
        dir=bin_dir, prefix=".coderabbit.verify.", delete=False
    ) as handle:
        staging_path = Path(handle.name)
    try:
        shutil.copyfile(binary_path, staging_path)
        staging_path.chmod(0o755)
    except OSError as exc:
        note = cleanup_staging(staging_path)
        if note:
            message = f"{exc}; {note}"
            raise OSError(message) from exc
        raise
    return staging_path


def cleanup_staging(staging_path: Path) -> str | None:
    """Remove a verification staging file, returning a note when it fails.

    Parameters
    ----------
    staging_path
        Staging path returned by :func:`stage_verified_binary`.

    Returns
    -------
    str or None
        A warning suitable for the operator when removal fails, otherwise
        ``None``. The caller decides how to report it so a cleanup failure
        never replaces the verification outcome.
    """
    try:
        staging_path.unlink(missing_ok=True)
    except OSError as exc:
        return f"Could not remove verification staging file: {exc}"
    return None
