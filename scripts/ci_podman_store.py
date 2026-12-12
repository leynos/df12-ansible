"""The Podman image store this repository's Molecule lane pulls into.

The measurement in :mod:`ci_image_store` decides what it reports; this module
decides how the store is reached. Keeping the process boundary here means the
measurement can be driven against a store that answers from a script, and the
only code that runs a command is code whose failures are all translated into
one error type.
"""

from __future__ import annotations

import dataclasses
import json
import shutil

# ruff: ignore[suspicious-subprocess-import] - the store is reached through
# the Podman command-line interface, which has no Python binding here.
import subprocess
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "ImageRecord",
    "ImageStore",
    "PodmanError",
    "PodmanImageStore",
    "resolve_podman",
]

# How long one Podman invocation may take before it is abandoned. Podman's own
# retries cover a pull that fails, not one that blocks, and a blocked pull would
# otherwise spend the job's 95-minute ceiling without reporting anything. The
# bound is far above the work: the two images were pulled in 4.3 s and 6.6 s on
# the first measured run, so five minutes is some forty times the slower of
# them and refuses only a request that has stopped making progress.
INVOCATION_TIMEOUT_SECONDS: typ.Final = 300.0

# Every way one invocation can fail short of returning its output. Each is
# translated into a `PodmanError`, so none reaches `main` as a traceback.
_INVOCATION_FAILURES: typ.Final = (
    subprocess.TimeoutExpired,
    subprocess.CalledProcessError,
    UnicodeDecodeError,
    OSError,
)


class PodmanError(RuntimeError):
    """Podman is unavailable, refused an invocation, or reported no image."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ImageRecord:
    """One named image's store size and immutable identity, when available.

    Attributes
    ----------
    size_bytes
        The size Podman reports for this named image reference.
    image_id
        The content-addressed ID Podman reports, or ``None`` when it is
        unavailable.
    digest
        The registry digest Podman reports, or ``None`` when unavailable.
    """

    size_bytes: int
    image_id: str | None
    digest: str | None


class ImageStore(typ.Protocol):
    """The image-store operations this measurement drives.

    The protocol exists so the measurement can be tested against a store that
    answers from a script rather than from a registry: a test that pulled real
    images would measure the network.
    """

    def pull(self, image: str) -> None:
        """Pull one image into the store.

        Parameters
        ----------
        image
            The image reference to pull.
        """

    def image_records(self) -> cabc.Mapping[str, ImageRecord]:
        """Report each named image's size and identity from one store listing.

        Returns
        -------
        cabc.Mapping[str, ImageRecord]
            Image records keyed by image reference.
        """


def _image_records(payload: str) -> cabc.Mapping[str, ImageRecord]:
    """Read named image records from Podman's JSON image listing.

    Parameters
    ----------
    payload
        The listing as Podman printed it.

    Returns
    -------
    cabc.Mapping[str, ImageRecord]
        Records keyed by image reference. An image the store holds without a
        name, such as one left behind by a replaced tag, has no reference to
        key it by and is left out.

    Raises
    ------
    PodmanError
        When the listing does not parse, or does not carry the shape the
        measurement reads. A silently empty mapping would report every pulled
        image as absent.
    """
    try:
        entries = json.loads(payload)
    except json.JSONDecodeError as error:
        message = f"podman image listing did not parse: {error}"
        raise PodmanError(message) from error
    if not isinstance(entries, list):
        message = f"podman image listing must be a list, got {type(entries)}"
        raise PodmanError(message)
    records: dict[str, ImageRecord] = {}
    for entry in typ.cast("list[object]", entries):
        records.update(_entry_records(entry))
    return records


def _entry_records(entry: object) -> cabc.Mapping[str, ImageRecord]:
    """Read one image listing entry, accepting Podman's field casing.

    Parameters
    ----------
    entry
        One element of Podman's JSON image listing.

    Returns
    -------
    cabc.Mapping[str, ImageRecord]
        The entry keyed by each name it carries, empty when it is unnamed.

    Raises
    ------
    PodmanError
        When the entry is not a mapping or reports a non-integer size. A
        Boolean size is one of those: ``bool`` is a subclass of ``int``, so a
        listing reporting ``true`` would otherwise be read as a one-byte
        image, and the store's total would be short by that image's whole
        size while reporting no fault.
    """
    if not isinstance(entry, dict):
        message = f"podman image entry must be a mapping, got {entry!r}"
        raise PodmanError(message)
    size = _field(entry, "Size")
    if isinstance(size, bool) or not isinstance(size, int):
        message = f"podman image entry reports no integer size: {entry!r}"
        raise PodmanError(message)
    names = _field(entry, "Names")
    if not isinstance(names, list):
        return {}
    record = ImageRecord(
        size_bytes=size,
        image_id=_nonempty_string(_field(entry, "Id")),
        digest=_nonempty_string(_field(entry, "Digest")),
    )
    return {name: record for name in names if isinstance(name, str)}


def _field(entry: dict[str, object], name: str) -> object:
    """Read a Podman JSON field in either documented casing.

    Returns
    -------
    object
        The first matching field value, or ``None`` when absent.
    """
    return entry.get(name, entry.get(name.lower()))


def _nonempty_string(value: object) -> str | None:
    """Keep a reported identity only when it is a non-blank string.

    Returns
    -------
    str or None
        The normalised value, or ``None`` when it is blank or not a string.
    """
    return value.strip().lower() if isinstance(value, str) and value.strip() else None


class PodmanImageStore:
    """An image store driven through the ``podman`` command."""

    def __init__(
        self,
        executable: str,
        timeout_seconds: float = INVOCATION_TIMEOUT_SECONDS,
    ) -> None:
        """Bind the store to one resolved executable.

        Parameters
        ----------
        executable
            The path to run. Resolved by the caller, so the command this
            invokes is decided once and is visible in any error.
        timeout_seconds
            How long one invocation may take. A caller that wants to prove
            the bound holds passes a small one.
        """
        self._executable = executable
        self._timeout_seconds = timeout_seconds

    def pull(self, image: str) -> None:
        """Pull one image into the store.

        Parameters
        ----------
        image
            The image reference to pull.
        """
        self._run(("pull", image))

    def image_records(self) -> cabc.Mapping[str, ImageRecord]:
        """Report every named image from one Podman JSON listing.

        Returns
        -------
        cabc.Mapping[str, ImageRecord]
            Image records keyed by image reference.
        """
        return _image_records(self._run(("images", "--format", "json")))

    def _run(self, arguments: tuple[str, ...]) -> str:
        """Run one Podman invocation and return its standard output.

        Parameters
        ----------
        arguments
            The arguments following the executable.

        Returns
        -------
        str
            The invocation's standard output.

        Raises
        ------
        PodmanError
            When the invocation cannot be started, exits non-zero, stops
            making progress for longer than the bound, or writes output this
            process cannot decode. The standard error is carried into the
            message, because a pull that fails for want of a credential and
            one that fails for want of a network are different findings.
        """
        command = (self._executable, *arguments)
        try:
            # ruff: ignore[subprocess-without-shell-equals-true] - a fixed
            # argument vector built from a resolved executable, with no shell.
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
                timeout=self._timeout_seconds,
            )
        except _INVOCATION_FAILURES as error:
            raise PodmanError(self._describe_failure(command, error)) from error
        return completed.stdout

    def _describe_failure(self, command: tuple[str, ...], error: Exception) -> str:
        """Say why one invocation failed, in the terms the report uses.

        ``UnicodeDecodeError`` is here because the output is decoded as UTF-8
        inside ``subprocess.run``, and it is a ``ValueError`` rather than an
        ``OSError``; without its own case, ``main`` would report a child's
        malformed byte as a traceback.

        Parameters
        ----------
        command
            The full argument vector, executable first.
        error
            One of the failures ``_run`` translates.

        Returns
        -------
        str
            The message the ``PodmanError`` carries.
        """
        shown = " ".join(command)
        match error:
            case subprocess.TimeoutExpired():
                return f"{shown} made no progress within {self._timeout_seconds:.0f} s"
            case subprocess.CalledProcessError(returncode=code, stderr=stderr):
                return f"{shown} exited {code}: {(stderr or '').strip()}"
            case UnicodeDecodeError():
                return f"{shown} wrote output that is not valid UTF-8: {error}"
            case _:
                return f"running {shown} failed: {error}"


def resolve_podman(name: str) -> str:
    """Resolve the Podman executable to an absolute path.

    Parameters
    ----------
    name
        The command to resolve.

    Returns
    -------
    str
        The resolved path.

    Raises
    ------
    PodmanError
        When the command is not on the path. The lane verifies rootless
        Podman before this step runs, so an absent command here means the
        step order changed rather than the image being unavailable.
    """
    resolved = shutil.which(name)
    if resolved is None:
        message = f"{name} is not on PATH"
        raise PodmanError(message)
    return resolved
