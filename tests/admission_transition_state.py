"""Read and tear down the state owned by one admission transition example.

The readers here turn the substitutes' managed home into the small host state
the model speaks about: restart intent, both legacy paths, the installed
receipt revision, console-script link validity and the rendered slot value.
They read the filesystem directly instead of asking the role, so a production
bug that misreports its own state cannot hide behind the oracle.
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import re
import time
import tomllib
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from admission_transition_fakes import FakeCommands

EXECUTABLES: typ.Final = (
    "build-limits-metrics",
    "build-limits-outcome-archive",
    "build-limits-recover",
    "build-limits-rustc",
    "build-limits-rustdoc",
    "build-limits-status",
    "build-limits-supervisor",
)
READY_TIMEOUT_SECONDS = 5
_RECEIPT_REVISION = re.compile(r"[?]rev=([0-9a-f]{40})(?![0-9a-f])")


class IsolationPreflightError(RuntimeError):
    """The fail-closed boundary or its teardown could not be proved."""


@dataclasses.dataclass(frozen=True, slots=True)
class HostState:
    """The host facts one transition leaves behind.

    Parameters
    ----------
    marker
        Whether the pending-restart marker exists.
    legacy_environment
        Whether the vendored uv tool environment exists.
    legacy_source
        Whether the vendored source directory exists.
    installed_revision
        Receipt revision, or ``None`` when no receipt names one.
    links_valid
        Whether all seven console-script links are current and executable.
    rendered_slots
        Rendered supervisor slot value, or ``None``.
    """

    marker: bool
    legacy_environment: bool
    legacy_source: bool
    installed_revision: str | None
    links_valid: bool
    rendered_slots: int | None


def read_host_state(fakes: FakeCommands) -> HostState:
    """Read the host facts from one example's managed home.

    Parameters
    ----------
    fakes
        Paths owned by the example.

    Returns
    -------
    HostState
        The state after the last converge.
    """
    return HostState(
        marker=fakes.marker.exists(),
        legacy_environment=fakes.legacy_environment.exists(),
        legacy_source=fakes.legacy_source.exists(),
        installed_revision=_installed_revision(fakes),
        links_valid=_links_valid(fakes),
        rendered_slots=_rendered_slots(fakes),
    )


def choose_synthetic_uid() -> str:
    """Choose a uid whose synthetic runtime directory is absent.

    Returns
    -------
    str
        A decimal uid no user manager has claimed.

    Raises
    ------
    IsolationPreflightError
        If the bounded search finds no absent runtime directory.
    """
    for candidate in range(60000, 61000):
        if not pathlib.Path(f"/run/user/{candidate}").exists():
            return str(candidate)
    message = "no synthetic uid with an absent runtime directory was found"
    raise IsolationPreflightError(message)


def ensure_process_gone(pid: int) -> None:
    """Require the supervisor process to be reaped.

    Parameters
    ----------
    pid
        Process id the controller owned.

    Raises
    ------
    IsolationPreflightError
        If the process is still present after the bounded wait. The controller
        owns and reaps the child; a reused pid cannot be verified as that
        child, so it is never signalled here.
    """
    if _wait_for_exit(pid):
        return
    message = f"supervisor process {pid} was still present after teardown"
    raise IsolationPreflightError(message)


def select_events(
    events: cabc.Iterable[dict[str, object]],
    *,
    kind: str | None = None,
    argument: str | None = None,
) -> list[dict[str, object]]:
    """Return the events matching every supplied criterion, in order.

    Parameters
    ----------
    events
        Substitute log events.
    kind
        Recorded ``kind`` value to require, when given.
    argument
        argv token to require, when given.

    Returns
    -------
    list[dict[str, object]]
        Matching events.
    """
    selected = [event for event in events if kind is None or event.get("kind") == kind]
    if argument is None:
        return selected
    return [event for event in selected if argument in event_argv(event)]


def event_argv(event: dict[str, object]) -> list[str]:
    """Return an event's recorded argument vector.

    Parameters
    ----------
    event
        One substitute log event.

    Returns
    -------
    list[str]
        The argument vector, or an empty list when absent.
    """
    value = event.get("argv")
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return typ.cast("list[str]", value)
    return []


def _wait_for_exit(pid: int) -> bool:
    """Wait briefly for a process to disappear.

    Returns
    -------
    bool
        ``True`` when the process is gone.
    """
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if not _process_exists(pid):
            return True
        time.sleep(0.05)
    return False


def _process_exists(pid: int) -> bool:
    """Report whether a process id is still present.

    Returns
    -------
    bool
        ``True`` while the process exists.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def active_tools(fakes: FakeCommands) -> pathlib.Path:
    """Return the tool directory of the release the role switched to.

    Returns
    -------
    pathlib.Path
        The `current` release's tool directory, under the role's default
        releases directory.
    """
    return fakes.home / ".local/share/buildlimits-releases/current/tools"


def _installed_revision(fakes: FakeCommands) -> str | None:
    """Read the installed receipt's revision.

    Returns
    -------
    str | None
        The revision, or ``None`` when no receipt names one.
    """
    receipt = active_tools(fakes) / "buildlimits/uv-receipt.toml"
    if not receipt.exists():
        return None
    matched = _RECEIPT_REVISION.search(receipt.read_text(encoding="utf-8"))
    return matched[1] if matched else None


def _links_valid(fakes: FakeCommands) -> bool:
    """Report whether every console-script link is current and executable.

    Returns
    -------
    bool
        ``True`` only when all six links resolve into the tool environment and
        their targets are executable regular files.
    """
    environment = active_tools(fakes) / "buildlimits/bin"
    environment_root = environment.resolve()
    for executable in EXECUTABLES:
        link = fakes.bin_dir / executable
        target = environment / executable
        if not link.is_symlink() or target.is_symlink():
            return False
        if not target.is_file():
            return False
        resolved = target.resolve()
        if not resolved.is_relative_to(environment_root):
            return False
        if link.resolve() != resolved:
            return False
        if not os.access(target, os.X_OK):
            return False
    return True


def _rendered_slots(fakes: FakeCommands) -> int | None:
    """Read the rendered supervisor slot value.

    Returns
    -------
    int | None
        The slot value, or ``None`` when the configuration names none.

    Raises
    ------
    IsolationPreflightError
        If the configuration is not valid TOML.
    """
    configuration = fakes.home / ".config/buildlimits/supervisor.toml"
    if not configuration.exists():
        return None
    try:
        with configuration.open("rb") as stream:
            document = tomllib.load(stream)
    except tomllib.TOMLDecodeError as error:
        message = f"invalid supervisor configuration: {error}"
        raise IsolationPreflightError(message) from error
    slots = document.get("slots")
    return slots if type(slots) is int else None
