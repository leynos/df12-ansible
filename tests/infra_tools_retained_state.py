"""Models and pure helpers for observing a retained infrastructure fixture.

`make molecule` keeps each infra_tools scenario's container alive and hands it
to the retained-preparation experiment. These dataclasses are the vocabulary
that experiment records: one archive and its root member, one installed
executable, and one consistent observation of the whole fixture. The helpers
render the exact fixture script text and read Ansible's play recap.

Nothing here starts, recreates or destroys a container.
"""

from __future__ import annotations

import dataclasses
import re
import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

SCENARIO_ENV = "INFRA_TOOLS_MOLECULE_SCENARIO"
INSTANCE_ENV = "INFRA_TOOLS_MOLECULE_INSTANCE"
COMMAND_ENV = "INFRA_TOOLS_MOLECULE_COMMAND"
ROLE_DIRECTORY_ENV = "INFRA_TOOLS_ROLE_DIRECTORY"
DRIVER_ENV = "CONTAINER_DRIVER"
SUFFIX_ENV = "MOLECULE_INSTANCE_SUFFIX"
STATE_ENV = "MOLECULE_EPHEMERAL_DIRECTORY"

DEFAULT_DRIVER = "podman"
EXEC_TIMEOUT_SECONDS = 120
OUTPUT_TAIL_CHARACTERS = 6000

FIXTURE_ROOT = "/opt/infra-tools-fixture"
# An overridden root containing spaces. Preparation's archive checks must pass
# the root to their shell as an argument; interpolating it unquoted would split
# every archive path at the spaces and mark both archives stale.
SPACED_FIXTURE_ROOT = "/opt/infra tools fixture"
MARKER_PATH = f"{FIXTURE_ROOT}/expected-state"
FIXTURE_SPEC = "/tmp/infra-tools-tofu.spec"  # ruff: ignore[hardcoded-temp-file] - Disposable container fixture path, not a host temporary file.
INSTALLED_ROOT = "/usr/local/bin"
SENTINEL_PATH = "/var/tmp/infra-tools-retained-sentinel"  # ruff: ignore[hardcoded-temp-file] - Disposable container fixture path, not a host temporary file.

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


@dataclasses.dataclass(frozen=True, slots=True)
class Archive:
    """One published fixture archive and how to read its root member.

    Attributes
    ----------
    name:
        Published archive file name under the fixture root.
    member:
        Root member name, which is also the fixture source script's name.
    staging:
        Staging file name a rebuild is published through. It is declared here
        so the cleanup expectation does not repeat the preparation's naming
        rules.
    reader:
        Command that writes the root member to standard output.
    """

    name: str
    member: str
    staging: str
    reader: tuple[str, ...]

    @property
    def path(self) -> str:
        """The published archive path inside the container."""
        return f"{FIXTURE_ROOT}/{self.name}"

    @property
    def source_path(self) -> str:
        """The fixture source script this archive packages."""
        return f"{FIXTURE_ROOT}/{self.member}"

    @property
    def staging_path(self) -> str:
        """The staging file a rebuild is published through."""
        return f"{FIXTURE_ROOT}/{self.staging}"


ARCHIVES = (
    Archive(
        name="tflint.zip",
        member="tflint",
        staging="tflint.new.zip",
        reader=("unzip", "-p", f"{FIXTURE_ROOT}/tflint.zip", "tflint"),
    ),
    Archive(
        name="conftest.tar.gz",
        member="conftest",
        staging="conftest.new.tar.gz",
        reader=("tar", "-xOzf", f"{FIXTURE_ROOT}/conftest.tar.gz", "conftest"),
    ),
)
TOOL_NAMES = ("tflint", "conftest")


@dataclasses.dataclass(frozen=True, slots=True)
class ToolState:
    """Observed state of one installed fixture executable.

    Attributes
    ----------
    exists:
        Whether the executable path exists.
    output:
        Trimmed ``--version`` output, empty when the path is absent.
    sha256:
        Digest of the installed bytes, empty when the path is absent.
    """

    exists: bool
    output: str
    sha256: str


@dataclasses.dataclass(frozen=True, slots=True)
class ArchiveState:
    """Observed digest and replacement identity of one published archive.

    Attributes
    ----------
    sha256:
        Digest of the archive's bytes.
    identity:
        Inode, size and modification time. A byte-identical rebuild still
        replaces the inode, so this is what distinguishes a rebuild from an
        untouched archive.
    """

    sha256: str
    identity: str


@dataclasses.dataclass(frozen=True, slots=True)
class Snapshot:
    """One observation of the retained fixture's observable state.

    Attributes
    ----------
    container_id:
        Runtime id of the observed instance.
    sentinel:
        Identity and digest of the ``/var/tmp`` sentinel.
    marker:
        Trimmed expected-state marker.
    archives:
        Published archive digests keyed by archive name.
    archive_identity:
        Inode, size and modification time of each published archive, keyed by
        archive name. A byte-identical rebuild still replaces the inode, so
        this is what distinguishes a rebuild from an untouched archive.
    members:
        Root member text keyed by archive name.
    member_sha256:
        Root member digests keyed by archive name.
    tools:
        Installed executable state keyed by tool name.
    """

    container_id: str
    sentinel: str
    marker: str
    archives: dict[str, str]
    archive_identity: dict[str, str]
    members: dict[str, str]
    member_sha256: dict[str, str]
    tools: dict[str, ToolState]


@dataclasses.dataclass(frozen=True, slots=True)
class RootRebuild:
    """Two forced preparations of one overridden fixture root.

    Attributes
    ----------
    config:
        Base configuration both preparations ran under.
    first:
        Archive states after the first preparation, which builds both.
    second:
        Archive states after the second, which must accept them unchanged.
    marker:
        Trimmed expected-state marker the overridden root records.
    staging_present:
        Whether each declared staging file remains, keyed by archive name.
    """

    config: Path
    first: dict[str, ArchiveState]
    second: dict[str, ArchiveState]
    marker: str
    staging_present: dict[str, bool]


def expected_script(output: str) -> str:
    """Return the fixture script text that prints *output*.

    Parameters
    ----------
    output:
        Exact version line the fixture script prints.

    Returns
    -------
    str
        Bytes the shared preparation writes as the fixture source.
    """
    return f"#!/bin/sh\nprintf '%s\\n' '{output}'\n"


def recap_counts(output: str, host: str) -> tuple[int, int]:
    """Return a play recap's changed and failed counts for *host*.

    Parameters
    ----------
    output:
        Combined Molecule output, possibly carrying ANSI escapes.
    host:
        Inventory host name whose recap line is read.

    Returns
    -------
    tuple[int, int]
        Changed and failed task counts.

    Raises
    ------
    AssertionError
        If the output carries no recap line for *host*.
    """
    plain = ANSI_ESCAPE.sub("", output)
    pattern = re.compile(
        rf"^{re.escape(host)}\s*:\s*ok=\d+\s+changed=(\d+)\s+"
        r"unreachable=\d+\s+failed=(\d+)",
        re.MULTILINE,
    )
    match = pattern.search(plain)
    if match is None:
        message = (
            f"the dry run must print a play recap for {host}: "
            f"{plain[-OUTPUT_TAIL_CHARACTERS:]}"
        )
        raise AssertionError(message)
    return int(match.group(1)), int(match.group(2))
