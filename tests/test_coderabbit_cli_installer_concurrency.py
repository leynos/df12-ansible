"""Concurrent execution tests for the CodeRabbit CLI installer.

These tests exercise installer state transitions that depend on more than one
process touching the managed install directory. They complement the behavioural
installer tests, which cover single-run success and failure paths, by verifying
that PID-scoped staging names and same-directory renames leave the role-facing
`coderabbit` binary and `cr` alias in a usable final state.
"""

import stat
import subprocess
import sys
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from coderabbit_installer_test_utils import (
    INSTALLER_PATH as CODERABBIT_INSTALLER,
)
from coderabbit_installer_test_utils import (
    write_default_release_fixture,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _communicate_pair_or_fail(
    first: subprocess.Popen[str],
    second: subprocess.Popen[str],
    timeout: float,
) -> tuple[tuple[str, str], tuple[str, str]]:
    """Read both installer processes or terminate them deterministically."""
    first_out: tuple[str, str] | None = None
    second_out: tuple[str, str] | None = None
    try:
        first_out = first.communicate(timeout=timeout)
        second_out = second.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        for proc in (first, second):
            if proc.poll() is None:
                proc.kill()
        if first_out is None:
            first_out = first.communicate()
        if second_out is None:
            second_out = second.communicate()
        msg = (
            "Installer subprocess timed out during concurrency test: "
            f"first={first_out!r} second={second_out!r}"
        )
        raise AssertionError(msg) from exc
    return first_out, second_out


def test_installer_succeeds_under_concurrent_execution(tmp_path: Path) -> None:
    """Concurrent installer runs must leave a valid binary and alias."""
    release_root = tmp_path / "releases"
    install_dir = tmp_path / "home/.local/bin"
    write_default_release_fixture(release_root)
    installer_env = {
        "CODERABBIT_DOWNLOAD_RETRIES": "1",
        "CODERABBIT_DOWNLOAD_URL": release_root.as_uri(),
        "CODERABBIT_INSTALL_DIR": str(install_dir),
        "HOME": str(tmp_path / "home"),
        "NO_COLOR": "1",
        "PATH": "/usr/bin:/bin",
        "PYTHONPATH": str(REPO_ROOT / "ansible"),
    }
    with (
        subprocess.Popen(
            # The checked-in installer path and fully controlled env isolate the test.
            [sys.executable, str(CODERABBIT_INSTALLER)],
            cwd=tmp_path,
            env=installer_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as first,
        subprocess.Popen(
            # The checked-in installer path and fully controlled env isolate the test.
            [sys.executable, str(CODERABBIT_INSTALLER)],
            cwd=tmp_path,
            env=installer_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as second,
    ):
        (first_stdout, first_stderr), (second_stdout, second_stderr) = (
            _communicate_pair_or_fail(first, second, timeout=30)
        )

    assert first.returncode == 0, (
        f"First installer failed: stdout={first_stdout!r} stderr={first_stderr!r}"
    )
    assert second.returncode == 0, (
        f"Second installer failed: stdout={second_stdout!r} stderr={second_stderr!r}"
    )
    assert (install_dir / "coderabbit").is_file(), "Installed coderabbit binary missing"
    assert (install_dir / "coderabbit").stat().st_mode & stat.S_IXUSR, (
        "Installed coderabbit binary is not user-executable"
    )
    assert (install_dir / "cr").is_symlink(), "cr alias symlink missing"
    assert (install_dir / "cr").resolve() == install_dir / "coderabbit", (
        "cr symlink does not resolve to installed coderabbit binary"
    )


def _start_slow_http_server(
    release_root: Path, delay: float = 0.3
) -> tuple[ThreadingHTTPServer, Thread]:
    """Start a threading HTTP server that delays ZIP responses to widen installer overlap."""

    class SlowHandler(SimpleHTTPRequestHandler):
        """Delay archive downloads so concurrent installers overlap."""

        def do_GET(self) -> None:
            """Delay archive responses to widen concurrent installer overlap."""
            if self.path.endswith(".zip"):
                time.sleep(delay)
            super().do_GET()

        def log_message(self, format: str, *args: object) -> None:  # ruff: ignore[builtin-argument-shadowing] - format matches the base override signature.
            """Suppress HTTP server request logging during tests."""
            del format, args

    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        lambda *args, **kwargs: SlowHandler(
            *args, directory=str(release_root), **kwargs
        ),
    )
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def test_concurrent_installers_do_not_delete_each_others_staging_files(
    tmp_path: Path,
) -> None:
    """Concurrent installers must not destroy each other's PID-scoped staging paths.

    This test widens the publish window with a slow local HTTP fixture, giving
    both processes time to reach the staging phase concurrently. Both runs must
    exit 0 and the final install state must be consistent.
    """
    release_root = tmp_path / "releases"
    install_dir = tmp_path / "home/.local/bin"
    write_default_release_fixture(release_root)

    server, thread = _start_slow_http_server(release_root)
    installer_env = {
        "CODERABBIT_DOWNLOAD_RETRIES": "1",
        "CODERABBIT_DOWNLOAD_URL": f"http://127.0.0.1:{server.server_port}",
        "CODERABBIT_INSTALL_DIR": str(install_dir),
        "HOME": str(tmp_path / "home"),
        "NO_COLOR": "1",
        "PATH": "/usr/bin:/bin",
        "PYTHONPATH": str(REPO_ROOT / "ansible"),
    }
    try:
        with (
            subprocess.Popen(
                [sys.executable, str(CODERABBIT_INSTALLER)],
                cwd=tmp_path,
                env=installer_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            ) as first,
            subprocess.Popen(
                [sys.executable, str(CODERABBIT_INSTALLER)],
                cwd=tmp_path,
                env=installer_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            ) as second,
        ):
            (first_stdout, first_stderr), (second_stdout, second_stderr) = (
                _communicate_pair_or_fail(first, second, timeout=30)
            )
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    assert first.returncode == 0, (
        f"First installer failed: stdout={first_stdout!r} stderr={first_stderr!r}"
    )
    assert second.returncode == 0, (
        f"Second installer failed: stdout={second_stdout!r} stderr={second_stderr!r}"
    )
    assert (install_dir / "coderabbit").is_file(), "Installed coderabbit binary missing"
    assert (install_dir / "cr").is_symlink(), "cr alias symlink missing"
    assert (install_dir / "cr").resolve() == install_dir / "coderabbit", (
        "cr symlink does not resolve to installed coderabbit binary"
    )
