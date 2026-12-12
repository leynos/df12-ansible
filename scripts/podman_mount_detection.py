#!/usr/bin/env python3
"""Decide whether the Podman connection's mount fast path can be disabled.

Ansible's `containers.podman` connection plugin offers a filesystem-mount fast
path for `put_file` and `fetch_file`. Podman refuses `podman mount` for a
rootless caller that has not entered `podman unshare` and whose storage driver
is not VFS, so on the Molecule lane that probe can cost a container round trip
per transfer and deliver nothing.

The decision is deliberately narrow. It names one runtime arrangement to
disable detection for and keeps the plugin's own default everywhere else,
including the arrangements whose answer cannot be established. Each outcome
carries a reason code so the record beside it says which condition was met.

This module is the policy alone: it reads no runtime, writes no file, and
touches no environment. :mod:`podman_runtime_context` measures the runtime and
publishes whatever decision this module returns.
"""

from __future__ import annotations

import dataclasses
import typing as typ

if typ.TYPE_CHECKING:
    from podman_runtime_context import RuntimeRecord

__all__ = [
    "DISABLE_DETECTION",
    "KEEP_DEFAULT_RULES",
    "MOUNT_DETECTION_VARIABLE",
    "UBICLOUD_RUNNER",
    "UNSTATED_RUNNER",
    "Decision",
    "decide",
]

# The plugin option this policy may set, spelled as the plugin's environment
# variable rather than as its connection variable: the environment reaches
# every scenario process a scheduler launches, and the connection variable
# would have to be threaded through each scenario's inventory instead.
MOUNT_DETECTION_VARIABLE: typ.Final = "ANSIBLE_PODMAN_MOUNT_DETECTION"
# The runner class this policy was measured on. The public lanes take a
# GitHub-hosted runner by default, and a fork's pull request always does, so
# either is a runtime nobody has measured and keeps the plugin's default. The
# name is the private repository's runner, set through `CI_RUNNER_CLASS`.
UBICLOUD_RUNNER: typ.Final = "ubicloud-standard-2"
# The runner class a record names when the workflow names none. It is a name
# of its own, never the measured runner, so an unset variable cannot claim the
# measurement for a runtime that was not measured.
UNSTATED_RUNNER: typ.Final = "unstated"
PODMAN_DRIVER: typ.Final = "podman"
VFS_DRIVER: typ.Final = "vfs"
# The value published when the fast path is known to be unavailable. It is the
# only value this policy ever produces, so nothing here can publish an empty
# one in place of the plugin's working default.
DISABLE_DETECTION: typ.Final = "false"


@dataclasses.dataclass(frozen=True, slots=True)
class Decision:
    """The one configuration decision this investigation may make.

    Attributes
    ----------
    value
        The value to write for :data:`MOUNT_DETECTION_VARIABLE`, or ``None``
        when nothing may be written. ``None`` does not mean "write false": a
        caller that wrote an empty value would turn the plugin's own default
        into an unparseable one.
    reason
        A fixed code naming the condition that decided the answer.
    """

    value: str | None
    reason: str


def _is_not_podman(record: RuntimeRecord) -> bool:
    """Whether this run is not using the Podman connection at all.

    Returns
    -------
    bool
        ``True`` when `MOLECULE_DRIVER` named something other than Podman.
    """
    return record.configured_driver != PODMAN_DRIVER


def _is_not_ubicloud(record: RuntimeRecord) -> bool:
    """Whether this runner is not the one the investigation measured.

    Returns
    -------
    bool
        ``True`` when the runner class differs from :data:`UBICLOUD_RUNNER`.
    """
    return record.runner != UBICLOUD_RUNNER


def _is_not_rootless(record: RuntimeRecord) -> bool:
    """Whether the store is rootful, or the runtime did not say it is rootless.

    Returns
    -------
    bool
        ``True`` when rootless was stated as ``False`` or left unstated. A
        rootful store's mount is a working fast path, and a silent runtime is
        not evidence of a rootless one.
    """
    return record.rootless is not True


def _driver_unknown(record: RuntimeRecord) -> bool:
    """Whether the runtime named no storage driver at all.

    Returns
    -------
    bool
        ``True`` when the driver field was absent or null. An unstated driver
        cannot be shown to be non-VFS, so the default stands.
    """
    return record.graph_driver is None


def _driver_is_vfs(record: RuntimeRecord) -> bool:
    """Whether the store uses VFS, the one driver rootless mount supports.

    Returns
    -------
    bool
        ``True`` for the VFS driver and ``False`` for every other, unknown
        included.
    """
    return record.graph_driver == VFS_DRIVER


def _service_not_local(record: RuntimeRecord) -> bool:
    """Whether the client is remote, or did not state that it is local.

    Returns
    -------
    bool
        ``True`` unless the runtime stated that the service is local. A remote
        client's store is not this process's to reason about.
    """
    return record.service_is_remote is not False


def _namespace_entered(record: RuntimeRecord) -> bool:
    """Whether the process is known to be inside a user namespace.

    Returns
    -------
    bool
        ``True`` only when the probe observed a container user namespace, where
        `podman mount` is permitted and detection must not be disabled.
    """
    return record.user_namespace_entered is True


def _namespace_unknown(record: RuntimeRecord) -> bool:
    """Whether the namespace could not be inspected.

    Returns
    -------
    bool
        ``True`` only when the probe could not read the process's mapping. That
        silence is not evidence that the fast path fails, so the default stands,
        but it is a distinct finding from an entered namespace and is recorded
        under its own code.
    """
    return record.user_namespace_entered is None


# The conditions that keep the plugin's own default, in evaluation order, each
# with the reason code the record carries. Ordering is part of the policy: the
# runtime can satisfy several at once, and the first match is what a reviewer
# reads. Kept as data rather than as a chain of `if` statements so a new
# exclusion is a row here and a test beside it, not another branch in a
# function that has to be re-read as a whole.
KEEP_DEFAULT_RULES: typ.Final = (
    (_is_not_podman, "driver-not-podman"),
    (_is_not_ubicloud, "runner-not-ubicloud"),
    (_is_not_rootless, "not-rootless"),
    (_namespace_entered, "user-namespace-entered"),
    (_namespace_unknown, "user-namespace-unknown"),
    (_driver_unknown, "graph-driver-unknown"),
    (_driver_is_vfs, "graph-driver-vfs"),
    (_service_not_local, "service-remote-or-unstated"),
)


def decide(record: RuntimeRecord, *, caller_value: str | None) -> Decision:
    """Choose whether mount detection may be disabled for this runner.

    The setting is only ever disabled for the one runtime this investigation
    measured: a rootless store, using a driver other than VFS, local to this
    process, driven by the Podman connection, from a process shown to be
    outside the container user namespace, whose caller expressed no preference.
    Every other arrangement keeps the plugin's own default — the ones the
    rootless guard lets through, such as VFS, a store entered through
    `podman unshare` and a rootful runner, as well as the ones whose answer
    cannot be established. A namespace that could not be inspected keeps the
    default too: silence is not evidence that the fast path fails.

    Parameters
    ----------
    record
        The runtime record.
    caller_value
        The caller's value for the setting, or ``None``. A blank value counts
        as no preference: publishing it back would replace the plugin's working
        default with an unparseable one, so "set to nothing" and "not set" are
        treated alike.

    Returns
    -------
    Decision
        The value to write, or ``None``, with the code that produced it. The
        value is either :data:`DISABLE_DETECTION` or ``None``; nothing here can
        publish an empty string.
    """
    if caller_value is not None and caller_value.strip():
        return Decision(None, "caller-preference")
    for keeps_default, reason in KEEP_DEFAULT_RULES:
        if keeps_default(record):
            return Decision(None, reason)
    return Decision(DISABLE_DETECTION, "rootless-non-vfs-outside-userns")
