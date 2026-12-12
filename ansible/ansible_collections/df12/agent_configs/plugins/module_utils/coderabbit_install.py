#!/usr/bin/env python3
"""Coordinate the managed CodeRabbit CLI installer.

Direct-execution boundary for ``CODERABBIT_*`` operations; Ansible is primary.
"""

from __future__ import annotations

import dataclasses
import os
import sys
import tempfile
import time
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_archive import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    EXTRACT_FAILED_MESSAGE,
    extract_archive,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_exec import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    COMMAND_TIMEOUT_SECONDS,
    CommandResult,
    run_command,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_http import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    DEFAULT_RETRIES,
    DEFAULT_TIMEOUT_SECONDS,
    detect_channel,
    download_file,
    download_text,
    parse_retry_count,
    parse_timeout_seconds,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_logging import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    LogEvent,
    LogMetrics,
    SpanEvent,
    elapsed_metrics,
    elapsed_ms,
    emit_lifecycle,
    emit_preparation_events,
    emit_span,
    emit_telemetry,
    log_and_close,
    log_event,
    print_error,
    print_logo_art,
    print_status,
    print_success,
    print_warning,
    start_lifecycle,
    timestamp_utc,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_paths import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    expand_home_dir,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_platform import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    ARCH_RELEASE_MAP,
    OS_RELEASE_MAP,
    InstallerError,
    check_required_tools,
    detect_platform,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_publish import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    publish_binary,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_verify import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    VerificationError,
    verify_installation,
)

DEFAULT_DOWNLOAD_URL = "https://cli.coderabbit.ai/releases"

__all__ = [
    "ARCH_RELEASE_MAP",
    "COMMAND_TIMEOUT_SECONDS",
    "DEFAULT_DOWNLOAD_URL",
    "DEFAULT_RETRIES",
    "DEFAULT_TIMEOUT_SECONDS",
    "EXTRACT_FAILED_MESSAGE",
    "OS_RELEASE_MAP",
    "CommandResult",
    "InstallConfig",
    "InstallerError",
    "LogEvent",
    "LogMetrics",
    "SpanEvent",
    "check_required_tools",
    "detect_channel",
    "detect_platform",
    "download_file",
    "download_text",
    "elapsed_metrics",
    "elapsed_ms",
    "emit_lifecycle",
    "emit_span",
    "emit_telemetry",
    "expand_home_dir",
    "extract_archive",
    "install_cli",
    "log_and_close",
    "log_event",
    "main",
    "parse_retry_count",
    "parse_timeout_seconds",
    "print_error",
    "print_logo_art",
    "print_status",
    "print_success",
    "print_warning",
    "publish_binary",
    "run_command",
    "timestamp_utc",
    "verify_installation",
]


@dataclasses.dataclass(frozen=True, slots=True)
class InstallConfig:
    """Configuration supplied by the installer adapter layer.

    Attributes
    ----------
    base_url
        Base URL for CodeRabbit release metadata and archive downloads.
    version
        Explicit CodeRabbit version, or ``None`` to resolve from ``base_url``.
    max_attempts
        Maximum release metadata and archive download attempts.
    timeout_seconds
        Per-request release metadata and archive download timeout in seconds.
    use_colour
        Whether operator-facing stderr messages should include ANSI colour.
    """

    base_url: str = DEFAULT_DOWNLOAD_URL
    version: str | None = None
    max_attempts: int = DEFAULT_RETRIES
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    use_colour: bool = True


def _archive_filename(release_target: tuple[str, str]) -> str:
    """Return the release archive filename for the given platform tuple."""  # ruff: ignore[docstring-missing-returns] - private helper contract.
    release_os, release_arch = release_target
    return f"coderabbit-{release_os}-{release_arch}.zip"


def _resolve_download_url(
    config: InstallConfig,
    release_target: tuple[str, str],
    temp_dir: Path,
) -> tuple[str, str]:
    """Resolve the version string and archive download URL."""  # ruff: ignore[docstring-missing-returns, docstring-missing-exception] - private helper contract.
    archive_name = _archive_filename(release_target)
    if config.version:
        print_status(f"Version: {config.version} (from CODERABBIT_VERSION)")
        return (
            config.version,
            f"{config.base_url}/{config.version}/{archive_name}",
        )
    try:
        fetched = download_text(
            f"{config.base_url}/latest/VERSION",
            temp_dir,
            max_attempts=config.max_attempts,
            timeout_seconds=config.timeout_seconds,
        )
    except OSError as exc:
        msg = "Failed to read version information"
        raise InstallerError(msg) from exc
    if not fetched:
        msg = "Failed to fetch version information"
        print_error(msg, use_colour=config.use_colour)
        raise InstallerError(msg)
    print_status(f"Version: {fetched}")
    return fetched, f"{config.base_url}/{fetched}/{archive_name}"


def _verify_and_report(bin_dir: Path, binary_path: Path) -> None:
    """Verify the extracted binary and report the stage outcome."""  # ruff: ignore[docstring-missing-exception] - raised for the caller.
    started_at = start_lifecycle("verify")
    failure = "could not verify CodeRabbit CLI install"
    success = "verified CodeRabbit CLI install"
    try:
        cleanup_note = verify_installation(bin_dir, binary_path=binary_path)
    except (VerificationError, OSError) as exc:
        log_and_close("verify", "failure", started_at, message=failure)
        print_error(failure)
        detail = getattr(exc, "diagnostic", None) or str(exc)
        if detail:
            print_warning(detail)
        raise
    log_and_close("verify", "success", started_at, message=success)
    print_success("Installation verified")
    if cleanup_note:
        print_warning(cleanup_note)


def _download_extract_verify_publish(
    bin_dir: Path, release_target: tuple[str, str], config: InstallConfig
) -> None:
    """Stage, download, extract, verify, then publish the CodeRabbit CLI."""
    archive_name = _archive_filename(release_target)
    with tempfile.TemporaryDirectory(prefix="coderabbit-install.") as temp_name:
        temp_dir = Path(temp_name)
        temp_dir.chmod(0o700)
        _version, download_url = _resolve_download_url(config, release_target, temp_dir)
        archive_path = temp_dir / archive_name
        print_status("Downloading CodeRabbit CLI...")
        download_file(
            download_url,
            archive_path,
            max_attempts=config.max_attempts,
            timeout_seconds=config.timeout_seconds,
        )
        binary_path = extract_archive(archive_path, temp_dir)
        _verify_and_report(bin_dir, binary_path)
        print_status(f"Installing to {bin_dir / 'coderabbit'}")
        publish_binary(binary_path, bin_dir)


def install_cli(
    bin_dir: Path,
    release_target: tuple[str, str],
    *,
    config: InstallConfig | None = None,
) -> None:
    """Download, extract, verify, and publish the CodeRabbit CLI.

    Parameters
    ----------
    bin_dir
        Directory receiving the published binary and alias.
    release_target
        Release OS and architecture labels for the current host.
    config
        Installer configuration, or ``None`` to use defaults.

    Raises
    ------
    InstallerError
        Raised when any install stage fails.
    """
    resolved_config = config or InstallConfig()
    resolved_config = dataclasses.replace(
        resolved_config, base_url=resolved_config.base_url.rstrip("/")
    )
    install_started_at = start_lifecycle("install")
    try:
        _download_extract_verify_publish(bin_dir, release_target, resolved_config)
    except InstallerError:
        metrics = elapsed_metrics(install_started_at)
        emit_lifecycle("install", outcome="failure", metrics=metrics)
        raise
    except OSError as exc:
        metrics = elapsed_metrics(install_started_at)
        emit_lifecycle("install", outcome="failure", metrics=metrics)
        msg = f"Failed to stage CodeRabbit CLI install: {exc}"
        log_event("install", "error", msg)
        raise InstallerError(msg) from exc
    log_and_close(
        "install",
        "success",
        install_started_at,
        message="completed CodeRabbit CLI install",
    )


def _raise_install_path_conflict(bin_dir: Path, cause: FileExistsError) -> None:
    """Raise a structured error when the install path is not a directory."""  # ruff: ignore[docstring-missing-exception] - private helper contract.
    msg = f"Install directory path exists but is not a directory: {bin_dir}"
    log_event("install", "error", msg)
    raise InstallerError(msg) from cause


def _prepare_install_dir(bin_dir: Path) -> None:
    """Ensure *bin_dir* is a writable directory, creating it when absent."""  # ruff: ignore[docstring-missing-exception] - private helper contract.
    started_at = time.monotonic()
    emit_preparation_events("start")
    if bin_dir.is_dir():
        emit_preparation_events("success", started_at)
        return
    print_status(f"Creating install directory: {bin_dir}")
    try:
        bin_dir.mkdir(parents=True, exist_ok=True)
    except FileExistsError as exc:
        emit_preparation_events("conflict", started_at)
        _raise_install_path_conflict(bin_dir, exc)
    except OSError as exc:
        emit_preparation_events("failure", started_at)
        msg = f"Failed to create install directory: {bin_dir}"
        log_event("install", "error", msg)
        raise InstallerError(msg) from exc
    emit_preparation_events("success", started_at)


def _print_completion(channel: str) -> None:
    """Print the appropriate completion message for the install channel."""
    if channel == "nightly":
        print_success("Installation complete (nightly)")
    else:
        print_success("Installation complete")


def _print_banner(channel: str, *, use_colour: bool) -> None:
    """Print the installer banner and any channel warning."""
    print_logo_art(use_colour=use_colour)
    if channel == "nightly":
        print_warning(
            "Installing from the NIGHTLY channel - these builds may be unstable"
        )


def main() -> int:
    """Run the CodeRabbit CLI installer.

    Returns
    -------
    int
        Zero on success, one on an installer or configuration error.
    """
    raw_download_url = os.environ.get("CODERABBIT_DOWNLOAD_URL") or ""
    use_colour = "NO_COLOR" not in os.environ
    install_config = InstallConfig(
        base_url=raw_download_url or DEFAULT_DOWNLOAD_URL,
        version=os.environ.get("CODERABBIT_VERSION") or None,
        max_attempts=parse_retry_count(os.environ.get("CODERABBIT_DOWNLOAD_RETRIES")),
        timeout_seconds=parse_timeout_seconds(
            os.environ.get("CODERABBIT_DOWNLOAD_TIMEOUT")
        ),
        use_colour=use_colour,
    )
    channel = detect_channel(os.environ.get("CODERABBIT_CHANNEL"), raw_download_url)
    _print_banner(channel, use_colour=use_colour)
    try:
        release_os, release_arch = detect_platform()
        check_required_tools()
        bin_dir = expand_home_dir(
            os.environ.get("CODERABBIT_INSTALL_DIR") or "~/.local/bin"
        )
        _prepare_install_dir(bin_dir)
        print_status(f"Install dir: {bin_dir}")
        install_cli(
            bin_dir,
            (release_os, release_arch),
            config=install_config,
        )
    except (InstallerError, OSError, ValueError) as exc:
        print_error(str(exc), use_colour=use_colour)
        diagnostic = getattr(exc, "diagnostic", None)
        if diagnostic:
            print_warning(diagnostic)
        return 1
    _print_completion(channel)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
