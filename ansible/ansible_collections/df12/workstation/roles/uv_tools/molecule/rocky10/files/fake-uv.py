#!/usr/bin/env python3
"""Fake uv executable used as a deterministic Molecule fixture.

The rocky10 uv_tools scenario places this script on PATH so role tasks can run
``uv tool`` commands without downloading packages or depending on network
access. It simulates the subset of uv needed by the role: recording installed
tool names, returning them from ``tool list``, and creating executable shims for
commands that Molecule verifies later.

Supported commands:
- tool list
- tool dir
- tool install [--force] [--reinstall] [options] <name | requirement>, where a
  requirement is ``<name> @ git+<url>[@<rev>]`` or ``git+<url>``
- tool uninstall <name>

The script writes JSON Lines command entries to the file named by UV_FAKE_LOG,
or to /tmp/fake-uv-log/uv-commands.jsonl when the environment variable is not
set. Installed tool state persists across invocations in installed-tools.json,
allowing separate Ansible tasks in the Molecule run to observe prior fake uv
install and uninstall operations.

Test-control environment variables:
- UV_FAKE_FAIL_CMD: fail a named subcommand (list, install, or uninstall).
- UV_FAKE_CORRUPT_STATE: when set to 1, write malformed JSON to the state file.
- UV_FAKE_LOCK_DELAY_SECS: hold the state lock for this many seconds before
  releasing it.
- UV_FAKE_STATE: override the installed-tools state file path.
- UV_FAKE_TOOL_DIR: override the shim output directory.
- UV_FAKE_TOOL_ROOT: override the isolated tool-environment root.
- UV_FAKE_LOCK_TIMEOUT_SECS: override the state lock acquisition timeout.

Concurrency safety:
State mutations (install and uninstall) and reads (tool list) are all
guarded by an exclusive ``fcntl.LOCK_EX`` advisory lock on a ``.lock``
sibling of the state file. Mutations are written atomically: the JSON
payload is flushed and fsync'd to a ``.tmp`` sibling and then renamed into
place with ``os.replace``. Both the lock file and the temporary file are
created with mode ``0o600`` to restrict access to the owning user.
"""

import errno
import fcntl
import json
import logging
import os
import pathlib
import shutil
import stat
import sys
import time
from collections.abc import Callable
from contextlib import contextmanager

logger = logging.getLogger(__name__)
# EX_TEMPFAIL (sysexits.h) marks a temporary failure the caller may retry.
LOCK_TIMEOUT_EXIT_CODE: int = 75
LOCK_TIMEOUT_SECS: float = 30.0
UV_FAKE_CORRUPT_STATE = "UV_FAKE_CORRUPT_STATE"
UV_FAKE_FAIL_CMD = "UV_FAKE_FAIL_CMD"
UV_FAKE_LOCK_DELAY_SECS = "UV_FAKE_LOCK_DELAY_SECS"
UV_FAKE_LOCK_TIMEOUT_SECS = "UV_FAKE_LOCK_TIMEOUT_SECS"
UV_FAKE_STATE = "UV_FAKE_STATE"
UV_FAKE_TOOL_DIR = "UV_FAKE_TOOL_DIR"
UV_FAKE_TOOL_ROOT = "UV_FAKE_TOOL_ROOT"


class LockTimeoutError(TimeoutError):
    """Raised when the fake uv state lock is not acquired in time."""


GIT_DONKEY_MANPAGES = (
    "git-donkey.1",
    "git-donkey-template.1",
    "git-fafo.1",
    "git-in.1",
    "git-incoming.1",
    "git-out.1",
    "git-outgoing.1",
    "git-plonk.1",
    "git-track.1",
)

TOOL_DIR = pathlib.Path(os.environ.get(UV_FAKE_TOOL_DIR, "/root/.local/bin"))
TOOL_ROOT = pathlib.Path(
    os.environ.get(UV_FAKE_TOOL_ROOT, "/root/.local/share/uv/tools")
)
STATE_PATH = pathlib.Path(
    os.environ.get(UV_FAKE_STATE, "/tmp/fake-uv-log/installed-tools.json")
)


def _log_command(argv: list[str]) -> None:
    """Append the fake uv invocation to the command log."""
    log_path = pathlib.Path(
        os.environ.get("UV_FAKE_LOG", "/tmp/fake-uv-log/uv-commands.jsonl")
    )
    log_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"argv": argv, "PATH": os.environ.get("PATH", "")}
    with log_path.open("a", encoding="utf-8") as log_file:
        log_file.write(json.dumps(entry) + "\n")


def _read_installed_tools() -> dict[str, str]:
    """Read fake uv tool state from disk."""
    if not STATE_PATH.exists():
        return {}
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        corrupt_path = STATE_PATH.with_suffix(".corrupt")
        os.replace(STATE_PATH, corrupt_path)
        logger.warning("Moved corrupt fake uv state to %s", corrupt_path)
        return {}


@contextmanager
def _open_dir_fd(path: pathlib.Path):
    """Open a directory fd and fsync it before closing."""
    dir_fd = os.open(str(path), os.O_RDONLY)
    try:
        yield dir_fd
        try:
            os.fsync(dir_fd)
        except OSError:
            logger.exception("fsync failed for directory %s", path)
            raise
    finally:
        os.close(dir_fd)


def _write_installed_tools(installed_tools: dict[str, str]) -> None:
    """Persist fake uv tool state to disk."""
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = STATE_PATH.with_suffix(".tmp")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as state_file:
        state_file.write(json.dumps(installed_tools, sort_keys=True))
        state_file.flush()
        try:
            os.fsync(state_file.fileno())
        except OSError:
            logger.exception("fsync failed for %s", tmp_path)
            raise
    try:
        os.replace(tmp_path, STATE_PATH)
    except OSError:
        logger.exception("os.replace failed (%s -> %s)", tmp_path, STATE_PATH)
        raise
    with _open_dir_fd(STATE_PATH.parent) as _dir_fd:
        pass


def _acquire_lock_with_timeout(fd: int, timeout: float = LOCK_TIMEOUT_SECS) -> None:
    """Acquire an exclusive fcntl lock, raising LockTimeoutError on timeout."""
    timeout = float(os.environ.get(UV_FAKE_LOCK_TIMEOUT_SECS, timeout))
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                raise
            if time.monotonic() >= deadline:
                message = f"Could not acquire lock on state file within {timeout}s"
                raise LockTimeoutError(message) from exc
            time.sleep(0.05)


@contextmanager
def _file_lock(lock_path: pathlib.Path):
    """Acquire and release the fake uv state lock."""
    fd = os.open(str(lock_path), os.O_WRONLY | os.O_CREAT, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as lock_file:
        logger.debug("Acquiring lock on %s", lock_path)
        _acquire_lock_with_timeout(lock_file.fileno())
        logger.debug("Lock acquired on %s", lock_path)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            logger.debug("Lock released on %s", lock_path)


def _locked_state_update(updater_fn: Callable[[dict[str, str]], bool]) -> None:
    """Update fake uv state under a lock."""
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock_path = STATE_PATH.with_suffix(".lock")
    with _file_lock(lock_path):
        installed_tools = _read_installed_tools()
        if updater_fn(installed_tools):
            _write_installed_tools(installed_tools)
        if delay := os.environ.get(UV_FAKE_LOCK_DELAY_SECS):
            time.sleep(float(delay))


def _fail_if_requested(subcommand: str) -> None:
    """Exit with a deterministic failure when tests request it."""
    if os.environ.get(UV_FAKE_FAIL_CMD) == subcommand:
        print(f"fake uv forced {subcommand} failure", file=sys.stderr)
        raise SystemExit(86)


def _lock_taking_subcommand(argv: list[str]) -> str | None:
    """Return the subcommand that takes the state lock, if any.

    Returns
    -------
    str | None
        The subcommand name, or ``None`` for an unsupported invocation.
    """
    match argv:
        case ["tool", "list"]:
            return "list"
        case ["tool", "install", _, *_]:
            return "install"
        case ["tool", "uninstall", _]:
            return "uninstall"
    return None


def _report_lock_timeout(
    subcommand: str, exc: LockTimeoutError, *, operation_completed: bool
) -> None:
    """Report a lock timeout without leaking command arguments."""
    phase = (
        "after the main operation completed, while checking state corruption"
        if operation_completed
        else "before the main operation completed"
    )
    logger.error(
        "fake uv tool %s lock timeout %s: could not acquire lock on %s: %s",
        subcommand,
        phase,
        STATE_PATH.with_suffix(".lock"),
        exc,
    )
    print(f"fake uv tool {subcommand} failed: {exc}", file=sys.stderr)


def _corrupt_state_if_requested() -> None:
    """Write malformed state so tests can exercise recovery paths."""
    if os.environ.get(UV_FAKE_CORRUPT_STATE) != "1":
        return

    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = STATE_PATH.with_suffix(f"{STATE_PATH.suffix}.tmp")
    lock_path = STATE_PATH.with_suffix(".lock")
    with _file_lock(lock_path):
        tmp_path.write_text("{not valid json\n", encoding="utf-8")
        tmp_path.chmod(0o600)
        tmp_path.replace(STATE_PATH)


def _tool_name_from_target(target: str) -> str:
    """Return the uv tool name represented by an install target."""
    if " @ " in target:
        return target.split(" @ ", maxsplit=1)[0].strip()
    normalized_target = _git_url_and_rev(target)[0].rstrip("/")
    tool_name = normalized_target.rsplit("/", maxsplit=1)[-1].split("==", maxsplit=1)[0]
    return tool_name.removesuffix(".git")


def _git_url_and_rev(target: str) -> tuple[str, str | None]:
    """Split a Git requirement into its repository URL and optional revision.

    Only an ``@`` in the final path segment starts a revision, so credentials
    earlier in the URL are not mistaken for one.
    """
    requirement = target.split(" @ ", maxsplit=1)[-1]
    head, _, last_segment = requirement.rpartition("/")
    if "@" not in last_segment:
        return requirement, None
    name, _, rev = last_segment.partition("@")
    return f"{head}/{name}", rev


def _requested_executables_from(argv: list[str]) -> list[str]:
    """Return package names requested with uv's executable-linking flag."""
    packages: list[str] = []
    for index, arg in enumerate(argv):
        if arg == "--with-executables-from" and index + 1 < len(argv):
            packages.extend(argv[index + 1].split(","))
    return packages


def _write_shim(tool_name: str) -> None:
    """Create a fake executable shim for a uv-managed command."""
    TOOL_DIR.mkdir(parents=True, exist_ok=True)
    shim_path = TOOL_DIR / tool_name
    shim_path.write_text(
        f"#!/usr/bin/env sh\nprintf '%s fake uv tool\\n' {tool_name!r}\n",
        encoding="utf-8",
    )
    shim_path.chmod(
        shim_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
    )


def _shim_name(tool_name: str) -> str:
    """Return the executable name a tool's package publishes."""
    return "nixie" if tool_name == "nixie-cli" else tool_name


def _write_tool_receipt(tool_name: str, target: str) -> None:
    """Write the receipt fields the role reads, in the layout uv uses.

    A Git requirement is recorded as ``git = "<url>[?rev=<rev>]"`` and every
    tool records where its executable was linked, as uv does.
    """
    environment = TOOL_ROOT / tool_name
    environment.mkdir(parents=True, exist_ok=True)
    requirement = f'name = "{tool_name}"'
    source_spec = target.split(" @ ", maxsplit=1)[-1]
    if source_spec.startswith("git+"):
        git_url, rev = _git_url_and_rev(source_spec)
        git_url = git_url.removeprefix("git+").rstrip("/").removesuffix(".git")
        source = f"{git_url}?rev={rev}" if rev else git_url
        requirement = f'{requirement}, git = "{source}"'
    shim = _shim_name(tool_name)
    (environment / "uv-receipt.toml").write_text(
        f"[tool]\nrequirements = [{{ {requirement} }}]\n"
        "entrypoints = [\n"
        f'    {{ name = "{shim}", install-path = "{TOOL_DIR / shim}", '
        f'from = "{tool_name}" }},\n'
        "]\n",
        encoding="utf-8",
    )


def _write_git_donkey_manpages() -> None:
    """Create the manual pages shipped by the git-donkey wheel."""
    man_dir = TOOL_ROOT / "git-donkey/share/man/man1"
    man_dir.mkdir(parents=True, exist_ok=True)
    for filename in GIT_DONKEY_MANPAGES:
        (man_dir / filename).write_text(
            f'.TH "{filename.removesuffix(".1")}" 1\n',
            encoding="utf-8",
        )


def _install_tool(argv: list[str]) -> None:
    """Record a fake uv tool install and create executable shims."""
    target = argv[-1]
    tool_name = _tool_name_from_target(target)

    def record_install(installed_tools: dict[str, str]) -> bool:
        """Record the tool and its files while holding the state lock."""
        installed_tools[tool_name] = "1.0.0"
        _write_tool_receipt(tool_name, target)
        _write_shim(_shim_name(tool_name))
        if tool_name == "git-donkey" and not target.startswith("git+"):
            _write_git_donkey_manpages()
        if "ansible-core" in _requested_executables_from(argv):
            _write_shim("ansible-playbook")
        return True

    _locked_state_update(record_install)


def _uninstall_tool(tool_name: str) -> None:
    """Remove a fake uv tool and its files under the state lock."""

    def record_uninstall(installed_tools: dict[str, str]) -> bool:
        """Remove the tool and its files while holding the state lock."""
        removed = installed_tools.pop(tool_name, None)
        environment = TOOL_ROOT / tool_name
        if environment.exists():
            shutil.rmtree(environment)
        (TOOL_DIR / _shim_name(tool_name)).unlink(missing_ok=True)
        return removed is not None

    _locked_state_update(record_uninstall)


def main() -> int:
    """Run the fake uv command."""
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    # To suppress logs in Molecule, set UV_FAKE_LOG_LEVEL once support is added.
    argv = sys.argv[1:]
    _log_command(argv)

    if argv == ["tool", "dir"]:
        print(TOOL_ROOT)
        return 0

    subcommand = _lock_taking_subcommand(argv)
    if subcommand is None:
        print(f"unsupported fake uv invocation: {argv}", file=sys.stderr)
        return 2

    operation_completed = False
    try:
        if subcommand == "list":
            _fail_if_requested(subcommand)
            snapshot: dict[str, str] = {}

            def _capture(installed_tools: dict[str, str]) -> bool:
                """Capture the locked fake uv state for listing."""
                snapshot.update(installed_tools)
                return False

            _locked_state_update(_capture)
            operation_completed = True
            for name, version in sorted(snapshot.items()):
                print(f"{name} v{version}")
        elif subcommand == "install":
            _fail_if_requested(subcommand)
            _install_tool(argv)
            operation_completed = True
            _corrupt_state_if_requested()
        else:
            _fail_if_requested(subcommand)
            _uninstall_tool(argv[2])
            operation_completed = True
            _corrupt_state_if_requested()
    except LockTimeoutError as exc:
        _report_lock_timeout(subcommand, exc, operation_completed=operation_completed)
        return LOCK_TIMEOUT_EXIT_CODE

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
