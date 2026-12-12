#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Install the CodeRabbit CLI from its release archive.

This is the ``df12.agent_configs.coderabbit_cli`` Ansible module. It uses
typed installation configuration to manage the CodeRabbit CLI archive,
publication paths, and alias, and returns structured state and path results.
Check mode resolves and reports the current installation state without
performing the installation transaction.
"""

from __future__ import annotations

import dataclasses
import enum
import os
import stat
import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils.agent_config_common import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    log_operation,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    DEFAULT_DOWNLOAD_URL,
    InstallConfig,
    InstallerError,
    _prepare_install_dir,
    check_required_tools,
    detect_channel,
    detect_platform,
    expand_home_dir,
    install_cli,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_failure import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    install_failure_fields,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_http import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    DEFAULT_RETRIES,
    DEFAULT_TIMEOUT_SECONDS,
)

DOCUMENTATION = r"""
---
module: coderabbit_cli
short_description: Install the CodeRabbit CLI
version_added: "1.0.0"
description:
  - Install the CodeRabbit CLI from its release archive.
  - The module resolves user-home shorthand, detects the release platform,
    downloads and validates the archive, then atomically publishes C(coderabbit)
    and its C(cr) alias.
  - Existing executable installations are preserved, matching the role's
    user-managed upgrade policy.
options:
  home_dir:
    description:
      - Home directory used by the role for CodeRabbit authentication files.
      - Supports C(~), C(~/...), C(~user), and C(~user/...) shorthand.
    type: path
    required: true
  install_dir:
    description:
      - Directory in which to install C(coderabbit) and C(cr).
      - Supports C(~), C(~/...), C(~user), and C(~user/...) shorthand.
    type: path
    required: true
  download_url:
    description:
      - Base URL for release metadata and archives.
      - C(file://) URLs are supported for deterministic tests.
    type: str
    default: https://cli.coderabbit.ai/releases
  version:
    description:
      - Exact release version to install.
      - When omitted, the module resolves the current release from C(download_url).
    type: str
  channel:
    description:
      - Release channel label recorded in structured results.
      - When omitted, C(nightly) is inferred from C(download_url); otherwise
        C(stable) is selected.
    type: str
  download_retries:
    description:
      - Number of download attempts for release metadata and archive retrieval.
    type: int
    default: 3
  download_timeout:
    description:
      - Per-request download timeout in seconds.
    type: float
    default: 300.0
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Install CodeRabbit CLI for the managed user
  df12.agent_configs.coderabbit_cli:
    home_dir: "~deploy"
    install_dir: "~deploy/.local/bin"

- name: Install a known CodeRabbit CLI release from an internal mirror
  df12.agent_configs.coderabbit_cli:
    home_dir: /home/deploy
    install_dir: /home/deploy/.local/bin
    download_url: https://packages.example.invalid/coderabbit
    version: v1.2.3
    channel: stable
"""

RETURN = r"""
changed:
  description: Whether the module installed CodeRabbit CLI.
  returned: always
  type: bool
home_dir:
  description: Resolved absolute home directory.
  returned: always
  type: str
install_dir:
  description: Resolved absolute installation directory.
  returned: always
  type: str
binary_path:
  description: Expected CodeRabbit executable path.
  returned: always
  type: str
alias_path:
  description: Expected C(cr) alias path.
  returned: always
  type: str
version:
  description: Exact release version requested, or an empty string for the
    current release.
  returned: always
  type: str
channel:
  description: Selected CodeRabbit release channel.
  returned: always
  type: str
"""


class _ExecutableFileState(enum.Enum):
    """Possible outcomes when inspecting a prospective CLI executable."""

    MISSING = enum.auto()
    NOT_EXECUTABLE = enum.auto()
    EXECUTABLE = enum.auto()


def _executable_file_state(path: Path) -> _ExecutableFileState:
    """Inspect *path* while preserving environmental filesystem failures.

    Returns
    -------
    _ExecutableFileState
        The filesystem state observed for *path*.

    Raises
    ------
    OSError
        Propagated when the filesystem state cannot be inspected.

    """  # ruff: ignore[docstring-extraneous-exception] - private helper contract.
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return _ExecutableFileState.MISSING
    if not stat.S_ISREG(mode) or not os.access(path, os.X_OK):
        return _ExecutableFileState.NOT_EXECUTABLE
    return _ExecutableFileState.EXECUTABLE


def _result_paths(home_dir: str, install_dir: str) -> tuple[Path, Path, Path, Path]:
    """Resolve module paths and return the CodeRabbit executable locations.

    Returns
    -------
    tuple[Path, Path, Path, Path]
        Resolved home, installation, executable, and alias paths.

    Raises
    ------
    ValueError
        Propagated when a named home directory cannot be found.
    OSError
        Propagated when either path cannot be resolved.

    """  # ruff: ignore[docstring-extraneous-exception] - private helper contract.
    resolved_home_dir = expand_home_dir(home_dir)
    resolved_install_dir = expand_home_dir(install_dir)
    return (
        resolved_home_dir,
        resolved_install_dir,
        resolved_install_dir / "coderabbit",
        resolved_install_dir / "cr",
    )


@dataclasses.dataclass(frozen=True, slots=True)
class CliInstallRequest:
    """Dependencies for the CodeRabbit CLI installation transaction.

    Attributes
    ----------
    install_dir
        Directory in which the installer publishes the CLI and its alias.
    binary_path
        Expected executable path after installation completes.
    config
        Download and release-selection settings for the installer.
    result
        Structured Ansible result fields included in installation failures.
    """

    install_dir: Path
    binary_path: Path
    config: InstallConfig
    result: dict[str, str]


def _install_request(
    module: AnsibleModule,
    install_dir: Path,
    binary_path: Path,
    result: dict[str, str],
) -> CliInstallRequest:
    """Build a validated installation request from module parameters.

    Returns
    -------
    CliInstallRequest
        Validated installation dependencies and structured result fields.
    """
    retries, timeout = _positive_download_settings(
        module.params["download_retries"], module.params["download_timeout"]
    )
    config = InstallConfig(
        base_url=module.params["download_url"],
        version=module.params["version"] or None,
        max_attempts=retries,
        timeout_seconds=timeout,
        use_colour=False,
    )
    return CliInstallRequest(
        install_dir=install_dir,
        binary_path=binary_path,
        config=config,
        result=result,
    )


def _install_cli(module: AnsibleModule, request: CliInstallRequest) -> None:
    """Install CodeRabbit CLI and verify that its executable was published."""
    try:
        check_required_tools()
        _prepare_install_dir(request.install_dir)
        install_cli(request.install_dir, detect_platform(), config=request.config)
        executable_state = _executable_file_state(request.binary_path)
    except (InstallerError, OSError, ValueError) as exc:
        log_operation(module, "coderabbit_cli", action="install_failed")
        module.fail_json(**install_failure_fields(exc), **request.result)
    if executable_state is not _ExecutableFileState.EXECUTABLE:
        module.fail_json(
            msg="CodeRabbit CLI installation did not create an executable binary",
            **request.result,
        )


def _positive_download_settings(retries: int, timeout: float) -> tuple[int, float]:
    """Return validated retry and timeout settings for installation.

    Returns
    -------
    tuple[int, float]
        The retry count and timeout in seconds, both confirmed positive.

    Raises
    ------
    ValueError
        If either value is not greater than zero. ``main()`` translates the
        message into a failed module result.
    """
    if retries <= 0:
        msg = "CodeRabbit CLI download retries must be greater than zero"
        raise ValueError(msg)
    if timeout <= 0:
        msg = "CodeRabbit CLI download timeout must be greater than zero"
        raise ValueError(msg)
    return retries, timeout


def _create_module() -> AnsibleModule:
    """Create the CodeRabbit CLI Ansible module boundary.

    Returns
    -------
    AnsibleModule
        Configured module instance for the CodeRabbit CLI parameters.
    """
    return AnsibleModule(
        argument_spec={
            "home_dir": {"type": "path", "required": True},
            "install_dir": {"type": "path", "required": True},
            "download_url": {"type": "str", "default": DEFAULT_DOWNLOAD_URL},
            "version": {"type": "str"},
            "channel": {"type": "str"},
            "download_retries": {"type": "int", "default": DEFAULT_RETRIES},
            "download_timeout": {"type": "float", "default": DEFAULT_TIMEOUT_SECONDS},
        },
        supports_check_mode=True,
    )


def main() -> None:
    """Install CodeRabbit CLI when its managed executable is absent."""
    module = _create_module()
    try:
        home_dir, install_dir, binary_path, alias_path = _result_paths(
            module.params["home_dir"], module.params["install_dir"]
        )
    except (OSError, ValueError) as exc:
        module.fail_json(msg=str(exc))

    result = {
        "home_dir": str(home_dir),
        "install_dir": str(install_dir),
        "binary_path": str(binary_path),
        "alias_path": str(alias_path),
        "version": module.params["version"] or "",
        "channel": detect_channel(
            channel=module.params["channel"] or None,
            download_url=module.params["download_url"],
        ),
    }
    try:
        request = _install_request(module, install_dir, binary_path, result)
    except ValueError as exc:
        module.fail_json(msg=str(exc))
    try:
        executable_state = _executable_file_state(binary_path)
    except OSError as exc:
        log_operation(module, "coderabbit_cli", action="install_failed")
        module.fail_json(msg=f"CodeRabbit CLI installation failed: {exc}", **result)
    if executable_state is _ExecutableFileState.EXECUTABLE:
        # An existing executable may be user-managed, so it is reported as
        # unchanged without verification. The install path removes a binary
        # whose verification failed, so an unverified installer artifact never
        # reaches this fast path.
        log_operation(
            module,
            "coderabbit_cli",
            action="already_installed",
            channel=result["channel"],
        )
        module.exit_json(changed=False, **result)
    if module.check_mode:
        log_operation(
            module,
            "coderabbit_cli",
            action="install",
            channel=result["channel"],
            check_mode=True,
        )
        module.exit_json(changed=True, **result)

    _install_cli(module, request)
    log_operation(
        module,
        "coderabbit_cli",
        action="installed",
        channel=result["channel"],
    )
    module.exit_json(changed=True, **result)


if __name__ == "__main__":
    main()
