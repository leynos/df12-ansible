"""HTTP and local-file download helpers for the CodeRabbit installer.

The CodeRabbit installer uses this module for every release-artifact and
metadata fetch. It keeps retry parsing, timeout parsing, local ``file://``
fixture support, and HTTP streaming in one adapter so the installer entry point
can stay focused on orchestration.

Public API
----------
parse_retry_count(value: str | None) -> int
    Normalize the configured download attempt count.
parse_timeout_seconds(value: str | None) -> float
    Normalize the configured per-request timeout.
download_text(url: str, work_dir: Path) -> str
    Fetch release metadata as UTF-8 text.
download_file(
    url: str,
    dest: Path,
    *,
    max_attempts: int = DEFAULT_RETRIES,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> None
    Fetch a release artifact into a destination path with retry backoff.

Examples
--------
>>> parse_retry_count("2")
2
>>> parse_timeout_seconds("0")
300.0
"""

from __future__ import annotations

import dataclasses
import math
import shutil
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_logging import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    elapsed_metrics,
    emit_lifecycle,
    emit_telemetry,
    log_and_close,
    log_event,
    start_lifecycle,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_platform import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    InstallerError,
)

DEFAULT_RETRIES = 3
MAX_RETRIES: int = 10
"""Maximum permitted download retry count regardless of environment input."""
DEFAULT_TIMEOUT_SECONDS = 300.0
CONNECT_TIMEOUT_SECONDS = 15.0
MAX_RETRY_DELAY_SECONDS = 60.0


def parse_retry_count(value: str | None) -> int:
    """Return a normalized positive download retry count.

    Parameters
    ----------
    value
        Raw retry count from the environment, or ``None`` when unset.

    Returns
    -------
    int
        Positive retry count. Missing or invalid values fall back to
        ``DEFAULT_RETRIES``; non-positive integers become one attempt.

    Examples
    --------
    >>> parse_retry_count(None)
    3
    >>> parse_retry_count("2")
    2
    >>> parse_retry_count("invalid")
    3
    >>> parse_retry_count("100")
    10
    """
    if not value:
        return DEFAULT_RETRIES
    try:
        retries = int(value, 10)
    except ValueError:
        return DEFAULT_RETRIES
    return min(MAX_RETRIES, max(1, retries))


def parse_timeout_seconds(value: str | None) -> float:
    """Return a positive download timeout in seconds.

    Parameters
    ----------
    value
        Raw timeout value from the environment, or ``None`` when unset.

    Returns
    -------
    float
        Positive timeout in seconds. Missing, invalid, zero, or negative
        values fall back to ``DEFAULT_TIMEOUT_SECONDS``.

    Examples
    --------
    >>> parse_timeout_seconds("2.5")
    2.5
    >>> parse_timeout_seconds("0")
    300.0
    """
    if not value:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        timeout = float(value)
    except ValueError:
        return DEFAULT_TIMEOUT_SECONDS
    return (
        timeout if math.isfinite(timeout) and timeout > 0 else DEFAULT_TIMEOUT_SECONDS
    )


def _copy_file_url(url: str, dest: Path) -> None:
    """Copy a local ``file://`` URL to a destination path.

    Raises
    ------
    InstallerError
        If the URL names an unsupported host.
    """
    parsed = urlparse(url)
    if parsed.netloc not in {"", "localhost"}:
        msg = f"unsupported file URL host: {parsed.netloc}"
        log_event("download", "error", msg)
        raise InstallerError(msg)
    source = Path(unquote(parsed.path))
    shutil.copyfile(source, dest)


def _fetch_to_path(url: str, dest: Path, timeout_seconds: float) -> None:
    """Fetch a URL to a destination path."""
    if url.startswith("file://"):
        _copy_file_url(url, dest)
        return
    timeout = httpx.Timeout(timeout_seconds, connect=CONNECT_TIMEOUT_SECONDS)
    with (
        httpx.Client(follow_redirects=True, timeout=timeout) as client,
        client.stream("GET", url) as response,
    ):
        response.raise_for_status()
        with dest.open("wb") as output:
            for chunk in response.iter_bytes():
                output.write(chunk)


@dataclasses.dataclass(frozen=True, slots=True)
class _DownloadSpec:
    """Target URL, destination path, and per-request timeout for one download."""

    url: str
    dest: Path
    timeout_seconds: float


def _attempt_download(
    spec: _DownloadSpec,
    attempt: int,
    max_attempts: int,
    started_at: float,
) -> tuple[bool, OSError | httpx.HTTPError | None]:
    """Execute one download attempt and apply exponential backoff on failure.

    Parameters
    ----------
    spec
        Download target bundling the source URL, destination path, and
        per-request timeout.
    attempt
        One-based index of the current attempt.
    max_attempts
        Total configured attempt count, used to decide whether to sleep.
    started_at
        Monotonic start time of the overall download, used for elapsed metrics.

    Returns
    -------
    tuple[bool, OSError | httpx.HTTPError | None]
        ``(True, None)`` on success; ``(False, exc)`` when the attempt
        fails with a retryable error.

    Raises
    ------
    InstallerError
        Re-raised immediately for non-retryable installer errors.
    """
    log_event(
        "download",
        "info",
        f"attempt {attempt} for CodeRabbit CLI artifact",
        elapsed_metrics(started_at, retry_count=attempt - 1),
    )
    try:
        _fetch_to_path(spec.url, spec.dest, spec.timeout_seconds)
    except InstallerError:
        raise
    except (OSError, httpx.HTTPError) as exc:
        metrics = elapsed_metrics(started_at, retry_count=attempt)
        log_event(
            "download",
            "warning",
            f"attempt {attempt} failed for CodeRabbit CLI artifact",
            metrics,
        )
        if attempt < max_attempts:
            emit_telemetry("download", "retry", metrics)
            retry_delay = min(2 ** (attempt - 1), MAX_RETRY_DELAY_SECONDS)
            time.sleep(retry_delay)
        return False, exc
    log_event(
        "download",
        "info",
        "completed CodeRabbit CLI artifact download",
        elapsed_metrics(started_at, retry_count=attempt - 1),
    )
    return True, None


def _download_error_message(exc: OSError | httpx.HTTPError | None) -> str:
    """Return a bounded public message for a failed download.

    Returns
    -------
    str
        Sanitized message describing the supplied download failure category.
    """
    match exc:
        case None:
            return "unknown download failure"
        case httpx.TimeoutException():
            return "download timed out"
        case httpx.HTTPStatusError(response=response):
            return f"download HTTP error status={response.status_code}"
        case httpx.HTTPError():
            return "download HTTP error"
        case OSError():
            return "download filesystem error"


def download_file(
    url: str,
    dest: Path,
    *,
    max_attempts: int = DEFAULT_RETRIES,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> None:
    """Download a file with configured retry and timeout behaviour.

    Parameters
    ----------
    url
        Source URL for the CodeRabbit release artifact. ``file://`` URLs are
        supported for tests and local fixtures.
    dest
        Destination path where the downloaded bytes are written.
    max_attempts
        Maximum number of download attempts.
    timeout_seconds
        Per-request timeout in seconds.

    Raises
    ------
    InstallerError
        Raised when all configured attempts fail.

    Notes
    -----
    Failed attempts use capped exponential backoff before retrying.
    """
    started_at = start_lifecycle("download")
    spec = _DownloadSpec(url=url, dest=dest, timeout_seconds=timeout_seconds)
    last_exc: OSError | httpx.HTTPError | None = None
    try:
        for attempt in range(1, max_attempts + 1):
            success, last_exc = _attempt_download(
                spec, attempt, max_attempts, started_at
            )
            if success:
                metrics = elapsed_metrics(started_at, retry_count=attempt - 1)
                emit_lifecycle("download", outcome="success", metrics=metrics)
                return
    except InstallerError:
        metrics = elapsed_metrics(started_at)
        emit_lifecycle("download", outcome="failure", metrics=metrics)
        raise
    log_and_close(
        "download",
        "failure",
        started_at,
        message="failed CodeRabbit CLI artifact download",
        retry_count=max(0, max_attempts - 1),
    )
    msg = _download_error_message(last_exc)
    raise InstallerError(msg) from last_exc


def download_text(
    url: str,
    work_dir: Path,
    *,
    max_attempts: int = DEFAULT_RETRIES,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> str:
    """Download a text file through the normal retry path.

    Parameters
    ----------
    url
        Source URL for the text file.
    work_dir
        Temporary directory used to stage the downloaded ``VERSION`` file.
    max_attempts
        Maximum number of download attempts.
    timeout_seconds
        Per-request timeout in seconds.

    Returns
    -------
    str
        Downloaded text content with leading and trailing whitespace removed.

    Raises
    ------
    InstallerError
        Propagated from :func:`download_file` when the download fails.
    OSError
        Propagated from :meth:`Path.read_text` when the downloaded file cannot
        be read.

    """  # ruff: ignore[docstring-extraneous-exception] - public contract documents exceptions propagated by collaborators.
    target = work_dir / "VERSION"
    download_file(
        url,
        target,
        max_attempts=max_attempts,
        timeout_seconds=timeout_seconds,
    )
    return target.read_text(encoding="utf-8").strip()


def detect_channel(channel: str | None = None, download_url: str = "") -> str:
    """Return the install channel inferred from the supplied values.

    Parameters
    ----------
    channel
        Explicit channel override, or ``None`` to infer from *download_url*.
    download_url
        Base download URL used for channel inference when *channel* is
        ``None``.

    Returns
    -------
    str
        Explicitly selected channel, or the inferred ``"nightly"`` or
        ``"stable"`` channel.
    """
    return channel or ("nightly" if "nightly" in download_url else "stable")
