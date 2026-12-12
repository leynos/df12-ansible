"""Install and read the fake systemd manager used by role tests.

The fake manager is a self-contained executable copied from
``agent_tools_fake_systemctl.py``. It cannot import repository modules at
runtime: the role's scrubbed ``PATH`` starts at the generated ``fake-bin``
directory, and the only importable code there is the fake itself. This module
therefore owns only the setup and inspection side that runs inside pytest.

Keeping the setup side here leaves the executable under the repository's
400-line module ceiling while the fake grows the strict CodeGraph engine model.
"""

from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

from agent_tools_fake_systemctl_common import (
    FAKE_SYSTEMCTL_OPTIONS_CONFLICT,
    FAKE_SYSTEMCTL_STATE_FILE,
    FakeSystemctlState,
)
from agent_tools_fake_systemctl_legacy import (
    _LODY_RUNTIME_RESPONSES,
    _RUNTIME_RESPONSES,
    _UNIT_FILE_RESPONSES,
)

# The fake runs from ``fake-bin`` with only that directory on the script's
# import path, so every module it needs is copied beside it.
FAKE_MODULES = (
    "agent_tools_fake_systemctl.py",
    "agent_tools_fake_systemctl_factory.py",
    "agent_tools_fake_systemctl_engine.py",
    "agent_tools_fake_systemctl_common.py",
    "agent_tools_fake_systemctl_legacy.py",
)


def _validate_state(state: FakeSystemctlState) -> None:
    """Reject fake manager states that have no defined response.

    Raises
    ------
    ValueError
        If a configured fake state has no defined response.
    """
    unsupported = tuple(
        f"{name} {value!r}"
        for name, value, supported in (
            ("CodeGraph runtime state", state.runtime_state, _RUNTIME_RESPONSES),
            ("CodeGraph unit-file state", state.unit_file_state, _UNIT_FILE_RESPONSES),
            ("Lody runtime state", state.lody_runtime_state, _LODY_RUNTIME_RESPONSES),
        )
        if value not in supported
    )
    if unsupported:
        message = "unsupported fake systemctl state: " + ", ".join(unsupported)
        raise ValueError(message)


def _select_state(
    state: FakeSystemctlState | None,
    **kwargs: object,
) -> tuple[FakeSystemctlState, bool]:
    """Return the selected state and preserve flag from compatibility arguments.

    Returns
    -------
    tuple[FakeSystemctlState, bool]
        The selected state and whether to keep an existing state file.

    Raises
    ------
    TypeError
        If an unknown keyword, a non-boolean preserve flag, or an options
        value of the wrong type is supplied.
    ValueError
        If both ``state`` and ``options`` are supplied.
    """
    supplied_options = kwargs.pop("options", None)
    preserve_state = kwargs.pop("preserve_state", False)
    if kwargs:
        message = f"unexpected keyword arguments: {sorted(kwargs)}"
        raise TypeError(message)
    if not isinstance(preserve_state, bool):
        message = "preserve_state must be a boolean"
        raise TypeError(message)
    if supplied_options is not None and not isinstance(
        supplied_options, FakeSystemctlState
    ):
        message = "options must be a FakeSystemctlState"
        raise TypeError(message)
    if state is not None and supplied_options is not None:
        raise ValueError(FAKE_SYSTEMCTL_OPTIONS_CONFLICT)
    return supplied_options or state or FakeSystemctlState(), preserve_state


def _install_fake(fake_bin: Path) -> None:
    """Copy the fake modules and write the executable with the test shebang."""
    module_directory = Path(__file__).resolve().parent
    for module_name in FAKE_MODULES:
        (fake_bin / module_name).write_bytes(
            (module_directory / module_name).read_bytes()
        )
    # The fake uses a Python 3.12 `type` statement. Pin the installed copy to
    # the interpreter running pytest rather than trusting whatever `python3`
    # PATH resolves to.
    source = (fake_bin / "agent_tools_fake_systemctl.py").read_bytes()
    _shebang, _, body = source.partition(b"\n")
    systemctl = fake_bin / "systemctl"
    systemctl.write_bytes(f"#!{sys.executable}\n".encode() + body)
    systemctl.chmod(0o755)


def write_fake_systemctl(
    fake_bin: Path,
    log_path: Path,
    state: FakeSystemctlState | None = None,
    **kwargs: object,
) -> None:
    """Install the fake ``systemctl`` executable with selected unit state.

    Parameters
    ----------
    fake_bin : Path
        Directory prepended to ``PATH`` for the role run.
    log_path : Path
        JSON-lines file receiving one recorded argv list per invocation.
    state : FakeSystemctlState | None, default=None
        Legacy positional runtime and unit-file state accepted by role tests.
    **kwargs : object
        ``options`` supplies the state under its newer name and
        ``preserve_state`` keeps an existing state file. Supplying both
        ``state`` and ``options`` is refused.
    """
    selected, preserve_state = _select_state(state, **kwargs)
    _validate_state(selected)
    fake_bin.mkdir(parents=True, exist_ok=True)
    _install_fake(fake_bin)
    state_path = fake_bin / FAKE_SYSTEMCTL_STATE_FILE
    if not (preserve_state and state_path.exists()):
        state_path.write_text(
            json.dumps(dataclasses.asdict(selected)), encoding="utf-8"
        )
    log_path.parent.mkdir(parents=True, exist_ok=True)


def read_systemctl_calls(log_path: Path) -> list[list[str]]:
    """Read the argument vectors recorded by the fake service manager.

    Parameters
    ----------
    log_path : Path
        JSON-lines file created by :func:`write_fake_systemctl`.

    Returns
    -------
    list[list[str]]
        One systemctl argument vector per invocation, in call order.
    """
    if not log_path.exists():
        return []
    return [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line
    ]


def read_systemctl_state(fake_bin: Path) -> dict[str, object]:
    """Return the state document the fake manager reports from.

    Parameters
    ----------
    fake_bin : Path
        Directory holding the fake executable and its state file.

    Returns
    -------
    dict[str, object]
        Parsed state document, including any persisted engine transitions.
    """
    path = fake_bin / FAKE_SYSTEMCTL_STATE_FILE
    return json.loads(path.read_text(encoding="utf-8"))


def read_systemctl_violations(log_path: Path) -> list[dict[str, object]]:
    """Read the strict engine model's refused argument vectors.

    Parameters
    ----------
    log_path : Path
        JSON-lines violations file configured on the engine model.

    Returns
    -------
    list[dict[str, object]]
        One mapping with ``argv`` and ``reason`` per refused call.
    """
    if not log_path.exists():
        return []
    return [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line
    ]
