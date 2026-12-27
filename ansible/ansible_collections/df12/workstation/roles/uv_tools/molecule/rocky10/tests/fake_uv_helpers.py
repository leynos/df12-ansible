"""Shared helpers for fake-uv Molecule fixture tests."""

from __future__ import annotations

import tempfile
import threading
import time
import typing as typ
from pathlib import Path

from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from types import ModuleType


# A bound on waiting for a thread or a process. It only ends a hung run: a
# passing test never waits for it, so it is generous enough that a loaded host
# cannot reach it.
HANG_TIMEOUT_SECS = 300


class FakeUvModule(typ.Protocol):
    """Structural type for the imported fake-uv script module."""

    GIT_DONKEY_MANPAGES: tuple[str, ...]
    LOCK_TIMEOUT_EXIT_CODE: int
    LockTimeoutError: type[TimeoutError]
    STATE_PATH: Path
    TOOL_DIR: Path
    TOOL_ROOT: Path
    json: ModuleType
    os: ModuleType
    shutil: ModuleType
    sys: ModuleType
    fcntl: ModuleType
    time: ModuleType

    def _write_installed_tools(self, tools: dict[str, str]) -> None:
        """Replace the recorded tool state with ``tools``."""
        ...

    def _read_installed_tools(self) -> dict[str, str]:
        """Return the recorded tool state."""
        ...

    def _locked_state_update(
        self, update: cabc.Callable[[dict[str, str]], bool]
    ) -> None:
        """Apply ``update`` to the tool state while holding the state lock."""
        ...

    def _install_tool(self, args: list[str]) -> None:
        """Record the tool named by a ``uv tool install`` argument list."""
        ...

    def _uninstall_tool(self, tool_name: str) -> None:
        """Remove the named tool from the recorded state."""
        ...

    def _write_tool_receipt(self, tool_name: str, target: str) -> None:
        """Write the install receipt for a tool and its install target."""
        ...

    def _tool_name_from_target(self, target: str) -> str:
        """Return the tool name embedded in an install target."""
        ...

    def main(self) -> int:
        """Run fake uv with the current process arguments."""
        ...


_tool_name_st = st.text(
    alphabet=st.characters(
        whitelist_categories=("Ll", "Lu", "Nd"),
        whitelist_characters="-_",
    ),
    min_size=1,
    max_size=24,
)


_tool_text = st.text(
    alphabet=st.characters(
        blacklist_categories=("Cs",),
        blacklist_characters="\x00",
    ),
    min_size=1,
    max_size=64,
)


def isolated[T](fake_uv: FakeUvModule, fn: cabc.Callable[[Path], T]) -> T:
    """Run a callback against isolated fake-uv state and tool directories.

    Parameters
    ----------
    fake_uv:
        Imported fake-uv module whose global paths are redirected temporarily.
    fn:
        Callback receiving the temporary state-file path. It may exercise the
        fake module and return any result type.

    Returns
    -------
    T
        The callback's result.

    Notes
    -----
    ``STATE_PATH`` and ``TOOL_ROOT`` are restored even when the callback raises.
    """
    with tempfile.TemporaryDirectory() as tmp:
        state_path = Path(tmp) / "state.json"
        original_state_path = fake_uv.STATE_PATH
        original_tool_dir = fake_uv.TOOL_DIR
        original_tool_root = fake_uv.TOOL_ROOT
        fake_uv.STATE_PATH = state_path
        fake_uv.TOOL_DIR = Path(tmp) / "bin"
        fake_uv.TOOL_ROOT = Path(tmp) / "tools"
        try:
            return fn(state_path)
        finally:
            fake_uv.STATE_PATH = original_state_path
            fake_uv.TOOL_DIR = original_tool_dir
            fake_uv.TOOL_ROOT = original_tool_root


def _capture_thread_error(
    target: cabc.Callable[[], None],
    errors: list[Exception],
    fatal_errors: list[BaseException],
    errors_lock: threading.Lock,
) -> None:
    """Run a target and record any exception raised by the worker."""
    try:
        target()
    except Exception as exc:
        with errors_lock:
            errors.append(exc)
    except BaseException as exc:
        with errors_lock:
            fatal_errors.append(exc)


def _assert_all_threads_joined(threads: list[threading.Thread]) -> None:
    """Fail when any worker thread remains alive after the join timeout."""
    if live_threads := [thread.name for thread in threads if thread.is_alive()]:
        message = (
            f"all worker threads should complete within the timeout: {live_threads!r}"
        )
        raise AssertionError(message)


def _assert_no_thread_errors(errors: list[Exception]) -> None:
    """Fail when any worker thread raises an exception."""
    if errors:
        message = f"worker threads should not raise exceptions: {errors!r}"
        raise AssertionError(message)


def _reraise_fatal_thread_errors(fatal_errors: list[BaseException]) -> None:
    """Re-raise the first fatal worker exception without wrapping it."""
    if fatal_errors:
        raise fatal_errors[0]


def run_threaded_targets(targets: cabc.Iterable[cabc.Callable[[], None]]) -> None:
    """Run targets in threads and fail when any worker raises."""
    errors: list[Exception] = []
    fatal_errors: list[BaseException] = []
    errors_lock = threading.Lock()

    threads = [
        threading.Thread(
            target=_capture_thread_error,
            args=(target, errors, fatal_errors, errors_lock),
        )
        for target in targets
    ]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + HANG_TIMEOUT_SECS
    for thread in threads:
        thread.join(timeout=max(0.0, deadline - time.monotonic()))

    _assert_all_threads_joined(threads)
    _reraise_fatal_thread_errors(fatal_errors)
    _assert_no_thread_errors(errors)


def apply_operation(fake_uv: FakeUvModule, operation: tuple[str, str]) -> None:
    """Apply a single install or uninstall operation against fake_uv."""
    action, name = operation
    if action == "install":
        fake_uv._install_tool(["tool", "install", name])
    else:
        fake_uv._uninstall_tool(name)


def compute_expected_state(operations: list[tuple[str, str]]) -> dict[str, str]:
    """Return the oracle state produced by applying operations sequentially."""
    expected: dict[str, str] = {}
    for action, name in operations:
        if action == "install":
            expected[name] = "1.0.0"
        else:
            expected.pop(name, None)
    return expected


def assert_tool_files_match_state(
    fake_uv: FakeUvModule, operations: list[tuple[str, str]]
) -> None:
    """Assert state, receipts and shims agree with the sequential oracle.

    Every tool left installed by ``operations`` must have a state entry, an
    environment receipt and a shim. Every tool the operations touched but left
    uninstalled must have none of the three, so a partial uninstall that drops
    the state entry but keeps its files is caught.

    Parameters
    ----------
    fake_uv:
        Imported fake-uv module whose paths ``isolated`` has redirected.
    operations:
        The install and uninstall operations that were applied.
    """
    expected = compute_expected_state(operations)
    assert fake_uv._read_installed_tools() == expected
    for name in {tool for _, tool in operations}:
        receipt = fake_uv.TOOL_ROOT / name / "uv-receipt.toml"
        shim = fake_uv.TOOL_DIR / ("nixie" if name == "nixie-cli" else name)
        is_installed = name in expected
        assert receipt.exists() is is_installed, f"{name} receipt mismatch"
        assert shim.exists() is is_installed, f"{name} shim mismatch"
