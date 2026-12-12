#!/usr/bin/python3
"""Model the Cargo commands used by the MCP CLI Molecule fixture.

The fixture supplies a fixed inventory of unrelated Cargo packages and keeps
the migrated legacy ``agent-browser`` record in a small JSON state document.
It records every supported command as one JSON Lines entry, serializes state
mutations with a stable sidecar lock, and atomically replaces state so a later
``cargo install --list`` observes the preceding mutation. This is deliberately
limited to the command forms exercised by the role; it is not Cargo itself.
"""

from __future__ import annotations

import fcntl
import json
import os
import sys
import typing as typ
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile, gettempdir

if typ.TYPE_CHECKING:
    import collections.abc as cabc

FAKE_CARGO_STATE = "MCP_CLI_FAKE_CARGO_STATE"
FAKE_CARGO_LOG = "MCP_CLI_FAKE_CARGO_LOG"
LEGACY_AGENT_BROWSER = "agent-browser"
DEFAULT_STATE_PATH = Path(gettempdir()) / "mcp-cli-fake-cargo-state.json"
DEFAULT_LOG_PATH = Path(gettempdir()) / "mcp-cli-fake-cargo.log"
WEAVE_SOURCE = "https://github.com/Ataraxy-Labs/weave.git?tag=v0.7.1#0000000"
MCP_SOURCE = "https://github.com/avelino/mcp.git?tag=v0.6.2#0000000"
_UNRELATED_PACKAGES = (
    "cargo-nextest",
    "cross",
    "mergiraf",
    "git-delta",
    "eza",
    "hyperfine",
    "flamegraph",
    "inferno",
    "merman-cli",
    "action-validator",
    "sccache",
    "leta",
    "srgn",
)



def _configured_path(variable_name: str, default: Path) -> Path:
    """Return a test override or the scenario fixture path.

    Returns
    -------
    Path
        The value of *variable_name*, or *default* when it is not configured.
    """
    return Path(os.environ.get(variable_name, default))


def _load_state(state_path: Path) -> dict[str, bool | str]:
    """Read and validate the legacy package state.

    Returns
    -------
    dict[str, bool | str]
        The state fields that describe the simulated installed packages.

    Raises
    ------
    ValueError
        If the JSON state does not contain the expected field types.
    """
    state = json.loads(state_path.read_text(encoding="utf-8"))
    valid_state = (
        isinstance(state, dict)
        and isinstance(state.get("legacy_agent_browser"), bool)
        and isinstance(state.get("mcp_installed"), bool)
        and isinstance(state.get("weave_cli_source"), str)
        and isinstance(state.get("weave_driver_source"), str)
    )
    if not valid_state:
        message = (
            "state must declare legacy_agent_browser, mcp_installed, and Weave sources"
        )
        raise ValueError(message)
    return {
        "legacy_agent_browser": state["legacy_agent_browser"],
        "mcp_installed": state["mcp_installed"],
        "weave_cli_source": state["weave_cli_source"],
        "weave_driver_source": state["weave_driver_source"],
    }


def _save_state(state_path: Path, state: dict[str, bool | str]) -> None:
    """Atomically replace the fixture package state."""
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=state_path.parent, delete=False
    ) as stream:
        temporary_path = Path(stream.name)
        try:
            stream.write(json.dumps(state, sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
            temporary_path.replace(state_path)
        finally:
            temporary_path.unlink(missing_ok=True)


def _lock_path(state_path: Path) -> Path:
    """Return the stable sidecar lock that protects *state_path*.

    Returns
    -------
    Path
        The adjacent lock file used by readers and mutations.
    """
    return state_path.with_name(f"{state_path.name}.lock")


@contextmanager
def _state_lock(state_path: Path, operation: int) -> cabc.Iterator[None]:
    """Hold a shared or exclusive lock while reading or updating fixture state."""
    with _lock_path(state_path).open("a", encoding="utf-8") as stream:
        fcntl.flock(stream, operation)
        yield


def _record(log_path: Path, argv: list[str]) -> None:
    """Append *argv* as one structured fixture command-log entry."""
    with log_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"argv": argv}) + "\n")


def _package_lines(state: dict[str, bool | str]) -> list[str]:
    """Return the reported installed-package lines for the current fixture state.

    Returns
    -------
    list[str]
        Cargo ``install --list`` records for the simulated package state.
    """
    lines = [f"{package} v0.0.0:" for package in _UNRELATED_PACKAGES]
    if state["legacy_agent_browser"]:
        lines.insert(3, f"{LEGACY_AGENT_BROWSER} v0.0.0:")
    lines.extend([
        f"weave-cli v0.7.1 ({state['weave_cli_source']}):",
        f"weave-driver v0.7.1 ({state['weave_driver_source']}):",
    ])
    if state["mcp_installed"]:
        lines.append(f"mcp v0.6.2 ({MCP_SOURCE}):")
    return lines


def _list_installed(state_path: Path, log_path: Path, argv: list[str]) -> None:
    """Record and print the fixture's current package metadata."""
    with _state_lock(state_path, fcntl.LOCK_SH):
        _record(log_path, argv)
        print("\n".join(_package_lines(_load_state(state_path))))


def _uninstall_legacy_agent_browser(
    state_path: Path, log_path: Path, argv: list[str]
) -> None:
    """Remove the seeded legacy package and record that mutation exactly once."""
    with _state_lock(state_path, fcntl.LOCK_EX):
        state = _load_state(state_path)
        if state["legacy_agent_browser"]:
            state["legacy_agent_browser"] = False
            _save_state(state_path, state)
        _record(log_path, argv)


def _install(state_path: Path, log_path: Path, argv: list[str], bin_dir: Path) -> None:
    """Apply the existing fake installs and update their reported metadata.

    Raises
    ------
    SystemExit
        If *argv* names an install target the fixture does not implement.
    """
    target = argv[-1]
    with _state_lock(state_path, fcntl.LOCK_EX):
        state = _load_state(state_path)
        if target == "weave-cli":
            state["weave_cli_source"] = WEAVE_SOURCE
            (bin_dir / "weave.version").write_text("0.7.1\n", encoding="utf-8")
        elif target == "weave-driver":
            state["weave_driver_source"] = WEAVE_SOURCE
            (bin_dir / "weave-driver.version").write_text("0.7.1\n", encoding="utf-8")
        elif target == "mcp":
            state["mcp_installed"] = True
            mcp_path = bin_dir / "mcp"
            mcp_path.write_text(
                "#!/usr/bin/env sh\nprintf 'mcp fixture\\n'\n", encoding="utf-8"
            )
            mcp_path.chmod(0o755)
        else:
            message = f"unsupported fake Cargo install target: {target}"
            raise SystemExit(message)
        _save_state(state_path, state)
        _record(log_path, argv)


def main(argv: list[str]) -> None:
    """Run a Cargo command form exercised by the MCP CLI role.

    Parameters
    ----------
    argv : list[str]
        Cargo arguments without the executable name. Supported forms are
        ``install --list``, the existing fake Weave and MCP installs, and
        ``uninstall --package agent-browser``.

    Raises
    ------
    SystemExit
        If fixture state is unreadable or invalid, or *argv* is unsupported.
    """
    try:
        state_path = _configured_path(FAKE_CARGO_STATE, DEFAULT_STATE_PATH)
        log_path = _configured_path(FAKE_CARGO_LOG, DEFAULT_LOG_PATH)
        bin_dir = Path(sys.argv[0]).resolve().parent
        match argv:
            case ["install", "--list"]:
                _list_installed(state_path, log_path, argv)
            case ["install", "--list", "--root", str()]:
                _list_installed(state_path, log_path, argv)
            case ["uninstall", "--package", "agent-browser"]:
                _uninstall_legacy_agent_browser(state_path, log_path, argv)
            case ["install", *_, str()] if argv[-1] in {
                "weave-cli",
                "weave-driver",
                "mcp",
            }:
                _install(state_path, log_path, argv, bin_dir)
            case _:
                message = f"unsupported fake Cargo invocation: {argv!r}"
                raise SystemExit(message)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        message = f"fake Cargo state error: {error}"
        raise SystemExit(message) from error


if __name__ == "__main__":
    main(sys.argv[1:])
