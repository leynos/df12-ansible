"""Describe validated Cargo requests and parse installed source metadata.

Queries receive an explicit runner so state handlers retain their injected
execution boundary without changing inherited process environments.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
import re
import typing as typ

if typ.TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule


@dataclasses.dataclass(frozen=True, slots=True)
class InstalledPackage:
    """Cargo install-list metadata for one installed package."""

    version: str
    git_url: str | None = None
    git_tag: str | None = None


@dataclasses.dataclass(slots=True)
class InstalledPackageQueryError(Exception):
    """Capture a failed Cargo query with standard mutable exception metadata.

    Attributes
    ----------
    rc : int
        Exit status of the failed installed-package query.
    stdout : str
        Query standard output retained for Ansible diagnostics.
    stderr : str
        Query standard error retained for Ansible diagnostics.
    cmd : list[str]
        Executed query command.

    Notes
    -----
    Tracebacks, causes, and diagnostic notes must remain assignable by Python's
    exception machinery. Successful query data retains its immutable schema.
    """

    rc: int
    stdout: str
    stderr: str
    cmd: list[str]

    def __post_init__(self) -> None:
        """Initialize the stable message without exposing command output."""
        # A slots dataclass replaces its class, so use the explicit base call.
        Exception.__init__(self, "Failed to query installed Cargo packages")


@dataclasses.dataclass(frozen=True, slots=True)
class InstalledPackageQuery:
    """Inputs for one Cargo installed-package query."""

    module: AnsibleModule
    cargo_bin: str
    crate_name: str
    env: dict[str, str]


class CargoBinstallParams(typ.TypedDict):
    """Validated parameters accepted by the cargo-binstall module."""

    name: str
    version: str | None
    git: str | None
    tag: str | None
    locked: bool
    state: typ.Literal["present", "absent"]
    cargo_path: str
    root: str | None
    no_confirm: bool
    force: bool


@dataclasses.dataclass(frozen=True, slots=True)
class HandlerContext:
    """Shared inputs threaded into the package state handlers.

    Bundling these values into one object keeps the handler signatures to a
    single argument instead of repeating the same long positional list.
    """

    module: AnsibleModule
    params: CargoBinstallParams
    cargo_bin: str
    env: dict[str, str]
    installed_version: str | None
    installed_git_url: str | None = None
    installed_git_tag: str | None = None


type CommandRunner = cabc.Callable[
    [AnsibleModule, list[str], dict[str, str] | None], tuple[int, str, str]
]
type InstalledPackageReader = cabc.Callable[
    [InstalledPackageQuery], InstalledPackage | None
]


@dataclasses.dataclass(frozen=True, slots=True)
class PresentStateDependencies:
    """Execution dependencies for present-state package management."""

    command_runner: CommandRunner
    installed_package_reader: InstalledPackageReader


def read_installed_package(
    query: InstalledPackageQuery,
    *,
    command_runner: CommandRunner,
) -> InstalledPackage | None:
    """Return Cargo package metadata parsed from ``cargo install --list``.

    Parameters
    ----------
    query
        The Cargo executable, package name, Ansible module, and environment
        used to query installed packages.
    command_runner
        Function that executes Cargo commands for the supplied module.

    Returns
    -------
    InstalledPackage or None
        Parsed package version and optional Git source metadata, or ``None``
        when Cargo does not list the requested package.

    Raises
    ------
    InstalledPackageQueryError
        If Cargo cannot produce its installed-package listing.

    Examples
    --------
    A listing line ``cargo-nextest v0.9.100:`` returns an
    ``InstalledPackage(version="0.9.100")`` instance.
    """
    cmd = [query.cargo_bin, "install", "--list"]
    rc, stdout, stderr = command_runner(query.module, cmd, query.env)
    if rc != 0:
        raise InstalledPackageQueryError(
            rc=rc,
            stdout=stdout,
            stderr=stderr,
            cmd=cmd,
        )

    return _parse_installed_package(stdout, query.crate_name)


def _parse_installed_package(
    installed_packages: str,
    crate_name: str,
) -> InstalledPackage | None:
    """Parse one package's metadata from a Cargo installed-package listing.

    Returns
    -------
    InstalledPackage | None
        The installed package metadata, or None when the requested crate is
        absent.
    """
    pattern = re.compile(
        rf"^{re.escape(crate_name)} v(?P<version>[^:\s]+)"
        rf"(?:\s+\((?P<source>[^)]+)\))?:$",
        re.MULTILINE,
    )
    match = pattern.search(installed_packages)
    if match is None:
        return None

    source = match.group("source")
    if source is None:
        return InstalledPackage(version=match.group("version"))

    source_without_revision, _, _ = source.partition("#")
    git_url, _, query_string = source_without_revision.partition("?")
    tag_match = re.search(r"(?:^|&)tag=(?P<tag>[^&#]+)", query_string)
    return InstalledPackage(
        version=match.group("version"),
        git_url=git_url,
        git_tag=tag_match.group("tag") if tag_match else None,
    )


@dataclasses.dataclass(frozen=True, slots=True)
class CompletedInstallation:
    """Result evidence passed from Cargo execution to post-install verification.

    Attributes
    ----------
    target : str
        Requested installation target.
    cmd : list[str]
        Executed Cargo command.
    stdout : str
        Standard output of the successful installation.
    stderr : str
        Standard error of the successful installation.
    """

    target: str
    cmd: list[str]
    stdout: str
    stderr: str
