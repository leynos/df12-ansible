"""Platform detection and host prerequisite checks for CodeRabbit install.

The installer uses this module before downloading anything so unsupported
hosts and missing post-install tools fail early with structured diagnostics.
It maps Python's host platform names to CodeRabbit release artifact names and
defines the shared ``InstallerError`` used for operator-facing failures.

Public API
----------
InstallerError
    Exception raised for unrecoverable installer failures.
detect_platform() -> tuple[str, str]
    Return the CodeRabbit release operating-system and architecture labels.
check_required_tools() -> None
    Verify required tools are available on ``PATH``.

Examples
--------
>>> sorted(OS_RELEASE_MAP)
['darwin', 'linux']
"""

from __future__ import annotations

import platform
import shutil

from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_logging import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    log_event,
    print_error,
    print_status,
)

OS_RELEASE_MAP = {"darwin": "darwin", "linux": "linux"}
ARCH_RELEASE_MAP = {
    "x86_64": "x64",
    "amd64": "x64",
    "arm64": "arm64",
    "aarch64": "arm64",
}


class InstallerError(Exception):
    """Raised when an unrecoverable installer error prevents installation.

    This exception marks failures that should be reported cleanly to the
    operator instead of producing a Python traceback, such as unsupported host
    platforms or missing prerequisites.

    Examples
    --------
    >>> try:
    ...     raise InstallerError("missing required tools: git")
    ... except InstallerError as exc:
    ...     str(exc)
    'missing required tools: git'
    """


def _release_label(name: str, mapping: dict[str, str], noun: str) -> str:
    """Return the release label for a host ``name``, or fail as unsupported."""  # ruff: ignore[docstring-missing-returns, docstring-missing-exception] - private helper contract.
    try:
        return mapping[name]
    except KeyError as exc:
        msg = f"unsupported {noun}: {name}"
        log_event("platform", "error", msg)
        raise InstallerError(msg) from exc


def detect_platform() -> tuple[str, str]:
    """Return the CodeRabbit release platform tuple for this host.

    Returns
    -------
    tuple[str, str]
        Release operating system and architecture names used in CodeRabbit
        artifact filenames.

    Raises
    ------
    InstallerError
        Raised when the host operating system or architecture is unsupported.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by _release_label on this module's behalf.
    os_name = platform.system().lower()
    machine = platform.machine().lower()
    release_os = _release_label(os_name, OS_RELEASE_MAP, "operating system")
    release_arch = _release_label(machine, ARCH_RELEASE_MAP, "architecture")
    print_status(f"Platform: {release_os}-{release_arch}")
    return release_os, release_arch


def check_required_tools() -> None:
    """Verify external tools required after installation are available.

    Raises
    ------
    InstallerError
        Raised when ``git`` is not available on ``PATH``.
    """
    if shutil.which("git") is not None:
        return
    msg = "missing required tools: git"
    log_event("tools", "error", msg)
    print_error(
        "Missing required tools:\n  - git\nPlease install git before proceeding"
    )
    raise InstallerError(msg)
