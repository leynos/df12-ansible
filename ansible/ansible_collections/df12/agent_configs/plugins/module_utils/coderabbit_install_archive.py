"""Safe archive extraction helpers for the CodeRabbit installer.

The installer downloads CodeRabbit release artefacts as ZIP archives. This
module owns the extraction boundary: it rejects archive members that could
escape the temporary extraction directory, restores executable mode bits, and
returns the extracted ``coderabbit`` binary path for the publish step.

Public API
----------
extract_archive(archive_path: Path, temp_dir: Path) -> Path
    Extract a release archive into ``temp_dir`` and return the extracted
    ``coderabbit`` binary path.

Examples
--------
The example is illustrative: it needs a real release archive on disk, which a
docstring cannot supply, so it is not executed.

>>> from pathlib import Path
>>> binary = extract_archive(  # doctest: +SKIP
...     Path("coderabbit-linux-x64.zip"), Path("/tmp/work")
... )
>>> binary.name  # doctest: +SKIP
'coderabbit'
"""

from __future__ import annotations

import time
import zipfile
from pathlib import Path, PureWindowsPath

from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_logging import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    LogMetrics,
    elapsed_metrics,
    emit_span,
    log_event,
    print_error,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_platform import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    InstallerError,
)

EXTRACT_FAILED_MESSAGE = "failed to extract CodeRabbit CLI archive"


def extract_archive(archive_path: Path, temp_dir: Path) -> Path:
    """Extract a CodeRabbit ZIP archive and return the binary path.

    Parameters
    ----------
    archive_path
        Path to the downloaded CodeRabbit release ZIP archive.
    temp_dir
        Existing temporary directory used as the extraction root.

    Returns
    -------
    Path
        Path to the extracted ``coderabbit`` binary under ``temp_dir``.

    Raises
    ------
    InstallerError
        Raised when the archive cannot be opened, contains unsafe member
        paths, fails during extraction, or does not contain ``coderabbit``.
    """
    started_at = time.monotonic()
    emit_span("extract", "start", "start")
    try:
        with zipfile.ZipFile(archive_path) as archive:
            _safe_extract_archive(archive, temp_dir)
    except (OSError, zipfile.BadZipFile, InstallerError) as exc:
        _finish_extract(
            started_at,
            level="error",
            message="failed to extract CodeRabbit CLI archive",
            span_outcome="failure",
        )
        print_error(f"Failed to extract CodeRabbit CLI archive: {archive_path}")
        raise InstallerError(EXTRACT_FAILED_MESSAGE) from exc
    binary_path = temp_dir / "coderabbit"
    if not binary_path.is_file():
        msg = "Could not find coderabbit binary in downloaded archive"
        _finish_extract(
            started_at,
            level="error",
            message=msg,
            span_outcome="failure",
        )
        print_error(msg)
        raise InstallerError(msg)
    _finish_extract(
        started_at,
        level="info",
        message="extracted CodeRabbit CLI archive",
        span_outcome="success",
    )
    return binary_path


def _finish_extract(
    started_at: float,
    *,
    level: str,
    message: str,
    span_outcome: str,
) -> LogMetrics:
    """Log and close the extract span with elapsed timing.

    Returns
    -------
    LogMetrics
        Elapsed extraction timing metrics emitted for the completed span.
    """
    metrics = elapsed_metrics(started_at)
    log_event("extract", level, message, metrics)
    emit_span("extract", "finish", span_outcome, metrics)
    return metrics


def _safe_extract_archive(archive: zipfile.ZipFile, temp_dir: Path) -> None:
    """Extract archive members only when they stay inside *temp_dir*.

    Raises
    ------
    InstallerError
        If a member path escapes the extraction directory.
    """
    temp_dir_resolved = temp_dir.resolve()
    for member in archive.infolist():
        if _has_unsafe_archive_name(member.filename):
            msg = f"unsafe path in CodeRabbit CLI archive: {member.filename}"
            log_event("extract", "error", msg)
            raise InstallerError(msg)
        target_path = (temp_dir / member.filename).resolve()
        if not target_path.is_relative_to(temp_dir_resolved):
            msg = f"unsafe path in CodeRabbit CLI archive: {member.filename}"
            log_event("extract", "error", msg)
            raise InstallerError(msg)
        archive.extract(member, temp_dir)
        mode = member.external_attr >> 16
        if mode and not member.is_dir():
            target_path.chmod(mode & 0o777)


def _has_unsafe_archive_name(filename: str) -> bool:
    """Return whether an archive member name can escape extraction.

    Returns
    -------
    bool
        Whether the filename is absolute or contains a parent-directory
        component in a supported path syntax.
    """
    archive_parts = filename.replace("\\", "/").split("/")
    windows_path = PureWindowsPath(filename)
    return (
        Path(filename).is_absolute()
        or windows_path.is_absolute()
        or ".." in archive_parts
    )
