"""A logging ``systemctl`` substitute for the journald role tests."""

from __future__ import annotations

import json
import stat
import textwrap
import typing as typ

_JOURNALD_UNIT = "systemd-journald.service"

_FAKE_SYSTEMCTL_SCRIPT = textwrap.dedent(
    '''\
    #!/usr/bin/env python3
    """Record systemctl calls and report the fixture's journald state."""

    import json
    import pathlib
    import sys

    LOG_PATH = pathlib.Path({log_path!r})
    STATE_PATH = pathlib.Path({state_path!r})
    FAIL_RESTART = {fail_restart!r}
    FAIL_RESTART_STOPS_UNIT = {fail_restart_stops_unit!r}
    RESTART_LEAVES_FAILED = {restart_leaves_failed!r}
    RESTART_STATE = {restart_state!r}
    START_LEAVES_FAILED = {start_leaves_failed!r}
    ARGS = sys.argv[1:]
    with LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(ARGS) + "\\n")
    state = STATE_PATH.read_text(encoding="utf-8").strip()
    if ARGS == ["is-active", {unit!r}]:
        print(state)
        raise SystemExit(0 if state == "active" else 3)
    if ARGS == ["try-restart", {unit!r}]:
        if FAIL_RESTART:
            if FAIL_RESTART_STOPS_UNIT:
                STATE_PATH.write_text("failed", encoding="utf-8")
            raise SystemExit(1)
        if RESTART_LEAVES_FAILED:
            STATE_PATH.write_text("failed", encoding="utf-8")
        else:
            STATE_PATH.write_text(RESTART_STATE, encoding="utf-8")
        raise SystemExit(0)
    if ARGS == ["start", {unit!r}]:
        if not START_LEAVES_FAILED:
            STATE_PATH.write_text("active", encoding="utf-8")
        raise SystemExit(0)
    print("fake systemctl: unexpected call", ARGS, file=sys.stderr)
    raise SystemExit(2)
    '''
)


def _initial_state(config: FakeSystemctlConfig) -> str:
    """Return the state the fake reports before any call.

    Returns
    -------
    str
        ``failed``, ``active`` or ``inactive``.
    """
    if config.failed:
        return "failed"
    if config.active:
        return "active"
    return "inactive"


if typ.TYPE_CHECKING:
    from pathlib import Path


class FakeSystemctlConfig(typ.NamedTuple):
    """State the fake ``systemctl`` reports for one harness.

    Parameters
    ----------
    active : bool, default=True
        Whether ``is-active systemd-journald.service`` reports an active unit.
    fail_restart : bool, default=False
        Whether ``try-restart systemd-journald.service`` exits non-zero.
    fail_restart_stops_unit : bool, default=False
        Whether a failed restart also leaves the unit ``failed``, as when the
        restart stopped the daemon and its new start failed. When false, the
        failed restart leaves the reported state unchanged.
    restart_leaves_failed : bool, default=False
        Whether a *successful* restart still leaves the unit ``failed``.
    start_leaves_failed : bool, default=False
        Whether ``start`` exits zero without moving a failed unit to active.
    restart_state : str, default="active"
        The state a successful ``try-restart`` writes; ``activating`` models a
        restart that has not settled.
    failed : bool, default=False
        Whether the unit starts in the ``failed`` state.
    """

    active: bool = True
    fail_restart: bool = False
    fail_restart_stops_unit: bool = False
    restart_leaves_failed: bool = False
    start_leaves_failed: bool = False
    restart_state: str = "active"
    failed: bool = False


def write_fake_systemctl(
    fake_bin: Path,
    log_path: Path,
    config: FakeSystemctlConfig,
) -> Path:
    """Install a fake ``systemctl`` that records calls and reports journald.

    Parameters
    ----------
    fake_bin : Path
        Directory receiving the executable; the harness puts it first on
        ``PATH``.
    log_path : Path
        JSON-lines file receiving one argument vector per invocation.
    config : FakeSystemctlConfig
        State the fake manager reports. A ``start`` call moves a failed unit
        to ``active`` unless it is configured to leave it failed; a successful
        restart normally moves it to ``active`` but can be configured to leave
        it failed; a failed restart can also leave it failed.

    Returns
    -------
    Path
        Path of the executable fake.
    """
    fake_bin.mkdir(parents=True, exist_ok=True)
    state_path = fake_bin / "journald-state"
    state_path.write_text(_initial_state(config), encoding="utf-8")
    executable = fake_bin / "systemctl"
    executable.write_text(
        _FAKE_SYSTEMCTL_SCRIPT.format(
            log_path=str(log_path),
            state_path=str(state_path),
            fail_restart=config.fail_restart,
            fail_restart_stops_unit=config.fail_restart_stops_unit,
            restart_leaves_failed=config.restart_leaves_failed,
            restart_state=config.restart_state,
            start_leaves_failed=config.start_leaves_failed,
            unit=_JOURNALD_UNIT,
        ),
        encoding="utf-8",
    )
    executable.chmod(
        executable.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
    )
    return executable


def read_systemctl_calls(log_path: Path) -> list[list[str]]:
    """Return the argument vectors recorded by the fake ``systemctl``.

    Parameters
    ----------
    log_path : Path
        JSON-lines file written by :func:`write_fake_systemctl`.

    Returns
    -------
    list[list[str]]
        Recorded calls in invocation order, or an empty list.
    """
    if not log_path.exists():
        return []
    return [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def start_calls(calls: list[list[str]]) -> list[list[str]]:
    """Return only the calls that start the journal daemon.

    Parameters
    ----------
    calls : list[list[str]]
        Argument vectors recorded by the fake ``systemctl``.

    Returns
    -------
    list[list[str]]
        The start calls, in invocation order.
    """
    expected = ["start", _JOURNALD_UNIT]
    return [call for call in calls if call == expected]


def restart_calls(calls: list[list[str]]) -> list[list[str]]:
    """Return only the calls that restart the journal daemon.

    Parameters
    ----------
    calls : list[list[str]]
        Argument vectors recorded by the fake ``systemctl``.

    Returns
    -------
    list[list[str]]
        The restart calls, in invocation order.
    """
    expected = ["try-restart", _JOURNALD_UNIT]
    return [call for call in calls if call == expected]
