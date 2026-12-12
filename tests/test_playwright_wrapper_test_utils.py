"""Shared fixtures for Playwright MCP wrapper contract tests."""

import concurrent.futures as cf
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
WRAPPER_SCRIPT = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/files/playwright-mcp-podman"
)


def _write_executable(path: Path, content: str) -> None:
    """Write an executable fake command for one wrapper runtime test."""
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def require_wrapper_runtime() -> None:
    """Skip runtime tests when the wrapper's shell dependencies are absent."""
    if shutil.which("bash") is None or shutil.which("flock") is None:
        pytest.skip("bash and flock are required to execute the wrapper")


def _wrapper_environment(
    tmp_path: Path,
    bin_dir: Path,
    **overrides: str,
) -> dict[str, str]:
    """Build an isolated environment for the shipped wrapper executable.

    ``HOME`` is redirected to a scratch directory because the wrapper runs its
    bootstrap through ``bash -lc``, and a login shell re-derives ``PATH`` from
    the user's profile. A host that installs its own ``npm`` into
    ``$HOME/.local/bin`` would otherwise outrank the fake ``bin_dir`` prepared
    here, so the wrapper would exercise the real package manager instead of the
    stub and fail for a reason that has nothing to do with its behaviour.

    Redirecting ``HOME`` alone is not enough. A login shell reads
    ``/etc/profile`` first, and its ``pathmunge`` helper *prepends* every
    directory it adds, so a host that puts a package manager on the system
    profile still outranks the stub. The scratch home therefore carries a
    ``.bash_profile`` that re-prepends ``bin_dir``, which runs after
    ``/etc/profile`` and after ``~/.profile``. That keeps the stubs ahead for
    the login shell no matter what the host profile does.

    Parameters
    ----------
    tmp_path : Path
        Per-test temporary directory.
    bin_dir : Path
        Directory of fake commands that must win on ``PATH``.
    **overrides : str
        Variables that replace the defaults for this invocation.

    Returns
    -------
    dict[str, str]
        Environment for one wrapper process.
    """
    home_dir = tmp_path / "home"
    home_dir.mkdir(exist_ok=True)
    profile = home_dir / ".bash_profile"
    profile.write_text(
        f'export PATH={shlex.quote(str(bin_dir))}{os.pathsep}"$PATH"\n',
        encoding="utf-8",
    )
    return {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(home_dir),
        "PW_MCP_STATE_DIR": str(tmp_path / "state"),
        "PW_MCP_BROWSER": "chromium",
        **overrides,
    }


def _wait_for_markers(path: Path, expected_count: int) -> tuple[str, ...]:
    """Wait for fake bootstrap markers under a bounded test-controlled delay."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        markers = (
            tuple(path.read_text(encoding="utf-8").splitlines())
            if path.exists()
            else ()
        )
        if len(markers) >= expected_count:
            return markers
        time.sleep(0.01)
    markers = (
        tuple(path.read_text(encoding="utf-8").splitlines()) if path.exists() else ()
    )
    msg = f"timed out waiting for {expected_count} bootstrap markers; observed={markers!r}"
    raise AssertionError(msg)


def _completed_wrapper_result(
    future: cf.Future[subprocess.CompletedProcess[str]],
    name: str,
) -> subprocess.CompletedProcess[str]:
    """Return one bounded concurrent wrapper result with timeout diagnostics."""
    try:
        return future.result(timeout=6)
    except subprocess.TimeoutExpired as exc:
        msg = (
            f"{name} wrapper process timed out: stdout={exc.output!r} "
            f"stderr={exc.stderr!r}"
        )
        raise AssertionError(msg) from exc
    except TimeoutError as exc:
        msg = f"{name} wrapper process did not complete within six seconds"
        raise AssertionError(msg) from exc


def run_wrapper(
    env: dict[str, str],
    *,
    timeout: float = 60,
) -> subprocess.CompletedProcess[str]:
    """Run the wrapper through its installed executable entrypoint.

    Parameters
    ----------
    env : dict[str, str]
        Environment variables supplied to the wrapper process.
    timeout : float, default=60
        Maximum number of seconds to wait for the wrapper process.

    Returns
    -------
    subprocess.CompletedProcess[str]
        Text-capturing process result. Non-zero exit statuses are returned
        rather than raised, while a timeout propagates as
        ``subprocess.TimeoutExpired``.
    """
    return subprocess.run(
        [str(WRAPPER_SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
