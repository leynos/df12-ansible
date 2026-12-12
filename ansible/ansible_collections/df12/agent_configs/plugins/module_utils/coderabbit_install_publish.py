"""Binary publication helpers for the CodeRabbit CLI installer.

This module owns the final filesystem boundary: it stages, validates, and
atomically publishes the ``coderabbit`` binary and ``cr`` alias. Command
execution and verification live in ``coderabbit_install_verify`` so this
module stays focused on publication.

Public API
----------
publish_binary(binary_path: Path, bin_dir: Path) -> None
    Publish the installer artifact and alias into the install directory.
"""

from __future__ import annotations

import os
import shutil
import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_logging import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    log_and_close,
    start_lifecycle,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_platform import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    InstallerError,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


def publish_binary(binary_path: Path, bin_dir: Path) -> None:
    """Atomically publish the binary and ``cr`` alias into the install dir.

    Parameters
    ----------
    binary_path
        Path to the extracted CodeRabbit binary.
    bin_dir
        Destination directory that will receive ``coderabbit`` and ``cr``.

    Raises
    ------
    InstallerError
        Raised when staging, replacement, or target validation fails.
    """
    started_at = start_lifecycle("publish")
    install_path = bin_dir / "coderabbit"
    alias_path = bin_dir / "cr"
    install_tmp_path = bin_dir / f".coderabbit.{os.getpid()}"
    alias_tmp_path = bin_dir / f".cr.{os.getpid()}"
    for stale_path in (install_tmp_path, alias_tmp_path):
        _remove_staging_path(stale_path)
    if install_path.is_dir():
        _fail_publish(
            f"install target is a directory: {install_path}",
            started_at,
            install_tmp_path,
            alias_tmp_path,
        )
    if alias_path.is_dir():
        _fail_publish(
            f"alias target is a directory: {alias_path}",
            started_at,
            install_tmp_path,
            alias_tmp_path,
        )
    try:
        shutil.copyfile(binary_path, install_tmp_path)
        install_tmp_path.chmod(0o755)
        alias_tmp_path.symlink_to("coderabbit")
        install_tmp_path.replace(install_path)
        alias_tmp_path.replace(alias_path)
    except OSError as exc:
        _remove_staging_path(install_tmp_path)
        _remove_staging_path(alias_tmp_path)
        message = "could not publish CodeRabbit CLI binary and alias"
        log_and_close(
            "publish",
            "failure",
            started_at,
            message=message,
            stage="install",
        )
        raise InstallerError(message) from exc
    log_and_close(
        "publish",
        "success",
        started_at,
        message="published CodeRabbit CLI binary and alias",
        stage="install",
    )


def _remove_staging_path(path: Path) -> None:
    """Remove a file, symlink, or directory staging path."""
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _fail_publish(
    message: str,
    started_at: float,
    install_tmp_path: Path,
    alias_tmp_path: Path,
) -> typ.NoReturn:
    """Log a publish failure, clean staging paths, and raise.

    Raises
    ------
    InstallerError
        Always raised with the supplied publish failure message.
    """
    _remove_staging_path(install_tmp_path)
    _remove_staging_path(alias_tmp_path)
    log_and_close(
        "publish",
        "failure",
        started_at,
        message=message,
        stage="install",
    )
    raise InstallerError(message)
