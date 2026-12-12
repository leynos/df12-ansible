#!/usr/bin/python3
"""Provide deterministic Cargo state for the ``rust_crates`` Molecule scenario.

The fixture implements the Cargo query, Weave installation, and legacy
agent-browser removal forms used by the role. It reads the simulated
installed-package listing from ``CARGO_FAKE_STATE``, updates that state after a
supported mutation, and records mutation arguments in the JSON-lines file
selected by ``CARGO_FAKE_LOG``. This lets the scenario exercise source-aware
replacement, migration, and idempotence without building the upstream crates
or accessing the network.

The state file is a small JSON document with an ``installed_lines`` list.
Installs serialize their read-modify-write and log operations with an
exclusive ``flock`` on a stable sidecar next to that state file, and create
that sidecar on demand. ``install --list`` is a query and creates nothing: it
reads the state directly, taking a shared lock only when an install has
already created the sidecar. State is validated at the command-line boundary
and written through a same-directory temporary file followed by an atomic
replacement, so a reader never observes a torn document. The command-line
boundary turns ``OSError`` and ``ValueError`` into a diagnostic
``SystemExit``. The lock protects concurrent installs, while the separate
state and log writes do not provide crash-transaction semantics across both
files. This fixture is test-only and is not a general Cargo implementation.
"""

from __future__ import annotations

import fcntl
import json
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

WEAVE_TAG = "v0.7.1"
WEAVE_VERSION = "0.7.1"
CORRECT_WEAVE_SOURCE = (
    f"https://github.com/Ataraxy-Labs/weave.git?tag={WEAVE_TAG}#abc1234"
)
# Cargo installs weave-cli's executable as ``weave``.
WEAVE_BINARIES = {"weave-cli": "weave", "weave-driver": "weave-driver"}


def _required_path(variable_name: str) -> Path:
    """Return the path configured by *variable_name*, failing clearly if absent."""
    value = os.environ.get(variable_name)
    if not value:
        message = f"{variable_name} must be set"
        raise SystemExit(message)
    return Path(value)


def _load_installed_lines(state_path: Path) -> list[str]:
    """Read the simulated ``cargo install --list`` lines."""
    state = json.loads(state_path.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or not isinstance(
        state.get("installed_lines"), list
    ):
        message = "state must contain an installed_lines list"
        raise ValueError(message)
    lines = state["installed_lines"]
    if not all(isinstance(line, str) for line in lines):
        message = "installed_lines entries must be strings"
        raise ValueError(message)
    return lines


def _save_installed_lines(state_path: Path, lines: list[str]) -> None:
    """Persist the simulated installed-package listing."""
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=state_path.parent, delete=False
    ) as stream:
        temporary_path = Path(stream.name)
        try:
            stream.write(json.dumps({"installed_lines": lines}, indent=2) + "\n")
            stream.flush()
            os.replace(temporary_path, state_path)
        finally:
            temporary_path.unlink(missing_ok=True)


def _record(log_path: Path, argv: list[str]) -> None:
    """Append one install invocation to the JSON-lines command log."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"argv": argv}) + "\n")


def _install_binary(root: Path, crate: str) -> None:
    """Install the fake executable and version sidecar for *crate*.

    Cargo installs a crate's executable under ``<root>/bin``. The role probes
    that executable's ``--version`` after installing, so a fixture that only
    rewrote Cargo metadata would fail the role's own verification.
    """
    source = os.environ.get("CARGO_FAKE_WEAVE")
    if not source:
        message = "CARGO_FAKE_WEAVE must be set"
        raise SystemExit(message)
    binary = root / "bin" / WEAVE_BINARIES[crate]
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_text(Path(source).read_text(encoding="utf-8"), encoding="utf-8")
    binary.chmod(0o755)
    binary.with_name(f"{binary.name}.version").write_text(
        f"{WEAVE_VERSION}\n", encoding="utf-8"
    )


def _install_weave(
    state_path: Path, log_path: Path, argv: list[str], root: Path
) -> None:
    """Record a Weave install, refresh fixture state, and install the binary."""
    crate = argv[-1]
    if crate not in {"weave-cli", "weave-driver"}:
        message = f"unexpected fake Cargo install target: {crate}"
        raise SystemExit(message)
    lines = [
        line
        for line in _load_installed_lines(state_path)
        if not line.startswith(f"{crate} ")
    ]
    lines.append(f"{crate} v{WEAVE_VERSION} ({CORRECT_WEAVE_SOURCE}):")
    _record(log_path, argv)
    _save_installed_lines(state_path, lines)
    _install_binary(root, crate)


def _uninstall_legacy_agent_browser(
    state_path: Path, log_path: Path, argv: list[str]
) -> None:
    """Remove the legacy agent-browser entry from fixture package state."""
    lines = [
        line
        for line in _load_installed_lines(state_path)
        if not line.startswith("agent-browser ")
    ]
    _record(log_path, argv)
    _save_installed_lines(state_path, lines)


def main(argv: list[str]) -> None:
    """Run one command supported by the fake Cargo interface.

    Parameters
    ----------
    argv : list[str]
        Cargo arguments without the executable name. The fixture accepts
        ``install --list`` and the pinned, forced Weave install command used by
        the role. It reports missing, unreadable, malformed, or schema-invalid
        state as a concise ``SystemExit`` diagnostic rather than exposing an
        implementation traceback.

    Returns
    -------
    None
        The command writes its result to standard output or updates the fixture
        state and command log.

    Raises
    ------
    SystemExit
        If a required environment variable is unset, state cannot be read or
        validated, an install targets an unsupported crate, or the invocation
        does not match a supported command.
    """
    try:
        _dispatch(argv, _required_path("CARGO_FAKE_STATE"))
    except (OSError, ValueError) as error:
        # Chain the cause: the interpreter prints only a SystemExit's message,
        # so the diagnostic stays concise while the original error is still
        # available to anything that inspects the exception.
        message = f"fake Cargo state error: {error}"
        raise SystemExit(message) from error


def _lock_path(state_path: Path) -> Path:
    """Return the stable sidecar lock beside the fixture state file."""
    return state_path.with_name(state_path.name + ".lock")


def _list_installed(state_path: Path) -> None:
    """Print the simulated listing without creating any fixture file.

    ``cargo install --list`` is a query: the role registers it with
    ``changed_when: false`` and only reads its output. Writers replace the
    state file atomically with :func:`os.replace`, so a reader always sees one
    complete document and needs no lock of its own. When an install has
    already created the sidecar this takes a shared lock on it, which waits
    out an in-flight write without ever creating the file.
    """
    lock_path = _lock_path(state_path)
    if not lock_path.exists():
        print("\n".join(_load_installed_lines(state_path)))
        return
    with lock_path.open("r", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        print("\n".join(_load_installed_lines(state_path)))


def _install_locked(state_path: Path, argv: list[str], root: Path) -> None:
    """Run a Weave install while holding the exclusive sidecar lock."""
    with _lock_path(state_path).open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _install_weave(state_path, _required_path("CARGO_FAKE_LOG"), argv, root)


def _uninstall_locked(state_path: Path, argv: list[str]) -> None:
    """Remove a legacy package while holding the fixture state lock."""
    with _lock_path(state_path).open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _uninstall_legacy_agent_browser(
            state_path, _required_path("CARGO_FAKE_LOG"), argv
        )


def _dispatch(argv: list[str], state_path: Path) -> None:
    """Route one invocation to the query or install path.

    The role queries the listing twice: once without ``--root`` for the mcp
    CLI guard, and once with the canonical Cargo root for the Weave guard.
    Both are read-only.

    The pinned tag is captured and compared in the guard. A bare
    ``WEAVE_TAG`` in the pattern would be a capture pattern, binding any tag
    and rebinding the name, so the fixture would accept a install the role
    never issues instead of reporting the drift.
    """
    match argv:
        case ["install", "--list"] | ["install", "--list", "--root", str()]:
            _list_installed(state_path)
        case [
            "install",
            "--git",
            "https://github.com/Ataraxy-Labs/weave.git",
            "--tag",
            str() as tag,
            "--locked",
            "--force",
            "--root",
            str() as root,
            str() as crate,
        ] if tag == WEAVE_TAG and crate in WEAVE_BINARIES:
            _install_locked(state_path, argv, Path(root))
        case ["uninstall", "--package", "agent-browser"]:
            _uninstall_locked(state_path, argv)
        case _:
            message = f"unsupported fake Cargo invocation: {argv!r}"
            raise SystemExit(message)


if __name__ == "__main__":
    main(sys.argv[1:])
