"""Shared helpers for Bun global package Ansible modules."""

import json
import os
from pathlib import Path

from ansible_collections.df12.packaging.plugins.module_utils.binary_common import (
    resolve_binary as resolve_binary,
)
from ansible_collections.df12.packaging.plugins.module_utils.package_commands import (
    package_install_target as package_install_target,
)
from ansible_collections.df12.packaging.plugins.module_utils.package_commands import (
    run as run,
)


def validate_package_request(
    name: str | None, spec: str | None, version: str | None
) -> None:
    """Reject supplied package request values that contain no text.

    Parameters
    ----------
    name : str | None
        Package name.
    spec : str | None
        Optional installation target.
    version : str | None
        Optional requested version.

    Raises
    ------
    ValueError
        If a supplied value is empty or whitespace only.
    """
    for label, value in (("name", name), ("spec", spec), ("version", version)):
        if value is not None and not value.strip():
            msg = f"bun_global {label} must not be empty: {value!r}"
            raise ValueError(msg)


def package_json_path(global_dir: str | Path, package_name: str) -> Path:
    """Build the package metadata path for a global Bun package.

    Parameters
    ----------
    global_dir : str | Path
        Bun global installation directory.
    package_name : str
        Package name installed under ``node_modules``.

    Returns
    -------
    Path
        Path to the package's ``package.json`` file.
    """
    return Path(global_dir) / "node_modules" / package_name / "package.json"


def read_json_document(path: Path, *, missing_ok: bool = False) -> object:
    """Read a JSON document, reporting its path if decoding fails.

    Parameters
    ----------
    path : Path
        Document to decode.
    missing_ok : bool, optional
        Return ``None`` if the document is absent.

    Returns
    -------
    object
        Decoded JSON value, or ``None`` when an absent file is permitted.

    Raises
    ------
    ValueError
        If the document is invalid or cannot be read.
    """
    try:
        with path.open(encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError as exc:
        if missing_ok:
            return None
        msg = f"{path} could not be read: {exc}"
        raise ValueError(msg) from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        msg = f"{path} does not contain valid JSON: {exc}"
        raise ValueError(msg) from exc
    except OSError as exc:
        msg = f"{path} could not be read: {exc}"
        raise ValueError(msg) from exc


def read_installed_version(pkg_json: Path) -> str | None:
    """Read the installed version from package metadata.

    Parameters
    ----------
    pkg_json : Path
        Path to a package ``package.json`` file.

    Returns
    -------
    str | None
        Installed package version, or ``None`` when metadata is absent.
    """
    data = read_json_document(pkg_json, missing_ok=True)
    if not isinstance(data, dict):
        return None
    version = data.get("version")
    return version if isinstance(version, str) else None


def _read_global_manifest(global_dir: str | Path) -> dict | None:
    """Read Bun's global ``package.json`` when it holds a JSON object.

    Parameters
    ----------
    global_dir : str | Path
        Bun's global installation directory.

    Returns
    -------
    dict | None
        The decoded manifest, or ``None`` when it is absent or not an object.
    """
    data = read_json_document(Path(global_dir) / "package.json", missing_ok=True)
    return data if isinstance(data, dict) else None


def read_installed_target(global_dir: str | Path, package_name: str) -> str | None:
    """Read a package's recorded install target from Bun's global manifest.

    Parameters
    ----------
    global_dir : str | Path
        Bun's global installation directory.
    package_name : str
        Package whose dependency entry is inspected.

    Returns
    -------
    str | None
        Recorded target, or None if it is absent or is not a string.
    """
    data = _read_global_manifest(global_dir)
    if data is None:
        return None
    dependencies = data.get("dependencies")
    if not isinstance(dependencies, dict):
        return None
    target = dependencies.get(package_name)
    return target if isinstance(target, str) else None


def is_trusted_dependency(global_dir: str | Path, package_name: str) -> bool:
    """Return whether a package is trusted for post-install scripts.

    Parameters
    ----------
    global_dir : str | Path
        Bun global installation directory.
    package_name : str
        Package name to check in trusted dependency metadata.

    Returns
    -------
    bool
        ``True`` when the package is listed as trusted.
    """
    data = _read_global_manifest(global_dir)
    if data is None:
        return False
    trusted_dependencies = data.get("trustedDependencies", [])
    return (
        isinstance(trusted_dependencies, list) and package_name in trusted_dependencies
    )


def trust_result_is_idempotent(stderr: str) -> bool:
    """Return whether Bun trust output means no work was needed.

    Parameters
    ----------
    stderr : str
        Standard error emitted by ``bun pm trust``.

    Returns
    -------
    bool
        ``True`` when Bun reported an already-idempotent trust result.
    """
    return "0 scripts ran" in stderr and (
        "already trusted" in stderr or "don't have scripts to run" in stderr
    )


def build_bun_env(global_dir: str | Path, global_bin_dir: str | Path) -> dict[str, str]:
    """Build the environment used by Bun lifecycle commands.

    Parameters
    ----------
    global_dir : str | Path
        Bun global installation directory.
    global_bin_dir : str | Path
        Bun global binary directory.

    Returns
    -------
    dict[str, str]
        Environment variables for Bun global installs and trusted scripts.
    """
    path = os.environ.get("PATH", "")
    global_dir_value = str(global_dir)
    global_bin_dir_value = str(global_bin_dir)
    return {
        "BUN_INSTALL_GLOBAL_DIR": global_dir_value,
        "BUN_INSTALL_BIN": global_bin_dir_value,
        "PATH": f"{global_bin_dir_value}:{path}" if path else global_bin_dir_value,
    }
