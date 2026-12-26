"""Shared helpers for Bun global package Ansible modules."""

import json
import os
import typing as typ
from pathlib import Path

from ansible_collections.df12.packaging.plugins.module_utils.binary_common import (
    resolve_binary as resolve_binary,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_manifest_state import (
    ManifestState,
    Unread,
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


def look_up(path: Path) -> bool | Unread:
    """Say whether ``path`` is there, on every Python version alike.

    ``Path.exists`` answers ``False`` for any ``OSError`` from Python 3.14, so
    it would take a refused lookup for absence.

    Parameters
    ----------
    path : Path
        The file to look for.

    Returns
    -------
    bool | Unread
        Whether it is there, or that this cannot be told.
    """
    try:
        path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return Unread(ManifestState.UNCLEAR, path, "could not be looked up")
    return True


def read_manifest(path: Path) -> dict | Unread:
    """Read a manifest that should hold a JSON object, raising nothing.

    What happened is told by the read itself, so that a file that appears or
    goes between a look and a read is not misjudged.

    Parameters
    ----------
    path : Path
        The ``package.json`` to read.

    Returns
    -------
    dict | Unread
        The object, or why there is none. ``cause`` is set whenever opening or
        decoding the file failed for another reason than that it is not there.
    """
    try:
        data = read_json_document(path)
    except ValueError as exc:
        return _unread(path, exc)
    if isinstance(data, dict):
        return data
    return Unread(ManifestState.WRONG_SHAPE, path, "does not have the expected shape")


def _unread(path: Path, failure: ValueError) -> Unread:
    """Classify a manifest by why ``read_json_document`` could not read it.

    Parameters
    ----------
    path : Path
        The manifest.
    failure : ValueError
        What the read raised.

    Returns
    -------
    Unread
        Absent for a path that leads nowhere, and otherwise unclear.
    """
    match failure.__cause__:
        case FileNotFoundError():
            return Unread(ManifestState.NOT_INSTALLED, path)
        case NotADirectoryError():
            return Unread(ManifestState.NOT_INSTALLED, path, cause=str(failure))
    # A refused lookup is worded as one; the read has already settled the state.
    refused = isinstance(look_up(path), Unread)
    problem = "looked up" if refused else "read or is not valid JSON"
    return Unread(ManifestState.UNCLEAR, path, f"could not be {problem}", str(failure))


def read_global_manifest(global_dir: str | Path) -> dict | Unread:
    """Read Bun's global ``package.json``, the one reader of that file.

    The failure rule: this reports, and never raises. A caller whose answer the
    run cannot do without, ``read_installed_target`` and
    ``is_trusted_dependency``, raises ``ValueError`` with the path and cause
    when opening or decoding the manifest failed, and otherwise takes a failed
    read to hold nothing: an absent manifest, or one of another shape. The
    trust decision keeps the report and asks ``bun pm trust``.

    Parameters
    ----------
    global_dir : str | Path
        Bun's global installation directory.

    Returns
    -------
    dict | Unread
        The decoded object, or why there is none.
    """
    return read_manifest(Path(global_dir) / "package.json")


def _required_member(global_dir: str | Path, key: str) -> object:
    """Return a member of the global manifest that the run cannot do without.

    Parameters
    ----------
    global_dir : str | Path
        Bun's global installation directory.
    key : str
        The member to take.

    Returns
    -------
    object
        The member, or ``None`` when the manifest is absent, is not an object
        or has no such member.

    Raises
    ------
    ValueError
        If the manifest cannot be read or decoded.
    """
    data = read_global_manifest(global_dir)
    if isinstance(data, Unread):
        if data.cause is not None:
            raise ValueError(data.cause)
        return None
    return data.get(key)


def read_installed_target(global_dir: str | Path, package_name: str) -> str | None:
    """Read a package's recorded install target from Bun's global manifest.

    A global manifest that cannot be read or decoded is a ``ValueError``, by the
    failure rule of ``read_global_manifest``.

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
    dependencies = _required_member(global_dir, "dependencies")
    if not isinstance(dependencies, dict):
        return None
    target = dependencies.get(package_name)
    return target if isinstance(target, str) else None


def is_trusted_dependency(global_dir: str | Path, package_name: str) -> bool:
    """Return whether a package is trusted for post-install scripts.

    A global manifest that cannot be read or decoded is a ``ValueError``, by the
    failure rule of ``read_global_manifest``.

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
    trusted = _required_member(global_dir, "trustedDependencies")
    return _names(trusted, package_name)


def lists_as_trusted(manifest: dict[str, typ.Any], package_name: str) -> bool:
    """Return whether a global manifest already read trusts a package.

    Parameters
    ----------
    manifest : dict[str, Any]
        The decoded global manifest.
    package_name : str
        Package name to look for.

    Returns
    -------
    bool
        ``True`` when the package is listed as trusted.
    """
    return _names(manifest.get("trustedDependencies"), package_name)


def _names(trusted: object, package_name: str) -> bool:
    """Return whether a ``trustedDependencies`` member names a package.

    Parameters
    ----------
    trusted : object
        The member, as decoded.
    package_name : str
        Package name to look for.

    Returns
    -------
    bool
        ``False`` for anything but a list that holds the name.
    """
    return isinstance(trusted, list) and package_name in trusted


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
