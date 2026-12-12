"""Coordinate deterministic process exits in admission role harness tests."""

from __future__ import annotations

import dataclasses
import os
import pathlib
import resource
import shutil
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed test argv uses no shell.
import sys
import time
import typing as typ
from contextlib import contextmanager

import pytest

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# Linux's sun_path holds this many bytes including the terminating null.
SUN_PATH_BYTES = 108


@dataclasses.dataclass(slots=True)
class SupervisorProcess:
    """Track the limited process and its controller/reaper."""

    controller: subprocess.Popen[bytes]
    pid: int
    socket_path: pathlib.Path

    def stop(self) -> None:
        """Stop and reap the limited process if it is still running."""
        if self.controller.poll() is None:
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                    connection.settimeout(5)
                    connection.connect(str(self.socket_path))
                    connection.sendall(b"x")
                    if connection.recv(1) != b"x":
                        pytest.fail("supervisor controller sent an invalid ack")
            except (ConnectionRefusedError, FileNotFoundError):
                # A preceding handshake may have closed the listener while the
                # controller is still exiting; wait for it below.
                pass
        self.controller.wait(timeout=5)


@contextmanager
def _start_supervisor_process(
    directory: pathlib.Path, *, nofile_limit: int
) -> cabc.Iterator[SupervisorProcess]:
    """Start a controller that owns and reaps the limited sleep process.

    Yields
    ------
    SupervisorProcess
        Controller handle and the process id exposed to the Ansible tasks.
    """
    socket_path = directory / "s.sock"
    if len(os.fsencode(socket_path)) >= SUN_PATH_BYTES:
        pytest.fail(f"supervisor socket path is too long: {socket_path}")
    pid_path = directory / "supervisor.pid"
    ready_path = directory / "supervisor.ready"
    # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell.
    with subprocess.Popen(
        [
            sys.executable,
            str(pathlib.Path(__file__).resolve()),
            "--supervisor-controller",
            str(pid_path),
            str(ready_path),
            str(socket_path),
            str(nofile_limit),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    ) as controller:
        deadline = time.monotonic() + 5
        while not ready_path.exists():
            if controller.poll() is not None:
                _, stderr = controller.communicate()
                detail = (stderr or b"").decode(errors="replace")
                pytest.fail(f"supervisor controller failed to start: {detail}")
            if time.monotonic() >= deadline:
                controller.terminate()
                _, stderr = controller.communicate(timeout=5)
                detail = (stderr or b"").decode(errors="replace")
                pytest.fail(f"supervisor controller did not become ready: {detail}")
            time.sleep(0.01)
        supervisor = SupervisorProcess(
            controller=controller,
            pid=int(pid_path.read_text(encoding="utf-8")),
            socket_path=socket_path,
        )
        try:
            yield supervisor
        finally:
            supervisor.stop()


def _write_fake_getent(
    bin_dir: pathlib.Path,
    stop_after_limits: pathlib.Path,
    socket_path: pathlib.Path,
) -> None:
    """Install a getent shim that waits until the process has been reaped."""
    real_getent = shutil.which("getent")
    if real_getent is None:
        pytest.fail("the admission role harness requires getent")

    path = bin_dir / "getent"
    path.write_text(
        f"""#!{sys.executable}
import pathlib
import socket
import subprocess
import sys
real = subprocess.run([{real_getent!r}, *sys.argv[1:]], capture_output=True, text=True)
if pathlib.Path({str(stop_after_limits)!r}).exists() and real.returncode == 0:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(10)
        connection.connect({str(socket_path)!r})
        connection.sendall(b'x')
        if connection.recv(1) != b'x':
            sys.stderr.write('supervisor-exit handshake failed\\n')
            raise SystemExit(1)
sys.stdout.write(real.stdout)
sys.stderr.write(real.stderr)
raise SystemExit(real.returncode)
""",
        encoding="utf-8",
    )
    path.chmod(0o755)


def _run_controller(
    pid_path: pathlib.Path,
    ready_path: pathlib.Path,
    socket_path: pathlib.Path,
    nofile_limit: int,
) -> int:
    """Run the reaper process used by the Ansible command fixture.

    Returns
    -------
    int
        Successful controller exit status.
    """
    resource.setrlimit(resource.RLIMIT_NOFILE, (nofile_limit, nofile_limit))
    with subprocess.Popen(
        ["/usr/bin/sleep", "120"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as supervisor:
        try:
            pid_path.write_text(str(supervisor.pid), encoding="utf-8")
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(str(socket_path))
                listener.listen(1)
                ready_path.touch()
                connection, _ = listener.accept()
                with connection:
                    if connection.recv(1) != b"x":
                        pytest.fail("supervisor controller received an invalid request")
                    if supervisor.poll() is None:
                        supervisor.terminate()
                    supervisor.wait(timeout=5)
                    connection.sendall(b"x")
        finally:
            if supervisor.poll() is None:
                supervisor.terminate()
            supervisor.wait(timeout=5)
    return 0


if __name__ == "__main__" and sys.argv[1:2] == ["--supervisor-controller"]:
    raise SystemExit(
        _run_controller(
            pathlib.Path(sys.argv[2]),
            pathlib.Path(sys.argv[3]),
            pathlib.Path(sys.argv[4]),
            int(sys.argv[5]),
        )
    )
