"""Shared utilities for CodeRabbit installer tests.

This module centralises the test-suite entry points for importing and running
the checked-in Python installer. `load_installer_module()` supports direct unit
tests and `run_installer()` exercises the subprocess-facing installer contract.
Snapshot redaction lives in `coderabbit_installer_log_redaction.py`.

Examples
--------
Load the installer module before testing individual functions:

>>> installer = load_installer_module()
>>> installer.parse_retry_count("1")
1

Run the installer against a local release fixture and assert on its captured
output. The example needs a temporary directory and a release fixture that a
docstring cannot supply, so it is not executed.

>>> result = run_installer(tmp_path, release_root)  # doctest: +SKIP
>>> result.returncode  # doctest: +SKIP
0
"""

from __future__ import annotations

import importlib.util
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import] - tests execute the checked-in installer.
import sys
import threading
import typing as typ
from contextlib import contextmanager
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import types

REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALLER_PATH = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/plugins/module_utils"
    / "coderabbit_install.py"
)
INSTALLER_DIR = INSTALLER_PATH.parent
DEFAULT_FIXTURE_VERSION = "v0.0.0-test"
DEFAULT_FIXTURE_SCRIPT = (
    "#!/usr/bin/env sh\n"
    'if [ "${1:-}" = "-V" ]; then\n'
    "  printf 'coderabbit 0.0.0-test\\n'\n"
    "  exit 0\n"
    "fi\n"
    "printf 'fake coderabbit\\n'\n"
)


class InstallOutcome(typ.NamedTuple):
    """Installer subprocess result paired with its release fixture root."""

    result: subprocess.CompletedProcess[str]
    release_root: Path


class OccupiedInstallOutcome(typ.NamedTuple):
    """Installer result with its release root and occupied install directory."""

    result: subprocess.CompletedProcess[str]
    release_root: Path
    install_dir: Path


def write_release_fixture(
    release_root: Path,
    *,
    version: str,
    script: str,
    executable_mode: int,
) -> None:
    """Write a local CodeRabbit release fixture with latest and versioned URLs.

    Parameters
    ----------
    release_root
        Root directory for the fake CodeRabbit release tree.
    version
        Version string written to ``latest/VERSION`` and used for the
        versioned archive directory.
    script
        Contents of the fake ``coderabbit`` executable.
    executable_mode
        Executable permission bits to add to the fake ``coderabbit`` file.
    """
    latest = release_root / "latest"
    versioned = release_root / version
    latest.mkdir(parents=True, exist_ok=True)
    versioned.mkdir(parents=True, exist_ok=True)
    binary = release_root / "coderabbit"
    binary.write_text(script, encoding="utf-8")
    binary.chmod(binary.stat().st_mode | executable_mode)
    for release_dir in (latest, versioned):
        with ZipFile(
            release_dir / "coderabbit-linux-x64.zip", "w", ZIP_DEFLATED
        ) as archive:
            archive.write(binary, "coderabbit")
    (latest / "VERSION").write_text(f"{version}\n", encoding="utf-8")


def write_default_release_fixture(release_root: Path) -> None:
    """Write the shared successful CodeRabbit release fixture."""
    write_release_fixture(
        release_root,
        version=DEFAULT_FIXTURE_VERSION,
        executable_mode=stat.S_IXUSR,
        script=DEFAULT_FIXTURE_SCRIPT,
    )


@contextmanager
def transient_release_server(release_root: Path) -> cabc.Iterator[str]:
    """Serve release fixtures with one transient HTTP failure first.

    Yields
    ------
    str
        Local HTTP base URL serving the release fixture.
    """

    class TransientHandler(SimpleHTTPRequestHandler):
        """Serve one transient failure before returning release fixtures."""

        failed_once = False

        def do_GET(self) -> None:
            """Fail the first request, then serve the fixture."""
            if not type(self).failed_once:
                type(self).failed_once = True
                self.send_response(503)
                self.end_headers()
                return
            super().do_GET()

        def log_message(self, format: str, *args: object) -> None:  # ruff: ignore[builtin-argument-shadowing, no-self-use] - format matches the base override signature.
            """Suppress HTTP server request logging during tests."""
            del format, args

    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        lambda *args, **kwargs: TransientHandler(
            *args, directory=str(release_root), **kwargs
        ),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def load_installer_module() -> types.ModuleType:
    """Load the checked-in installer module from its collection module path.

    This helper dynamically imports the collection utility and registers the
    module in `sys.modules` so dataclasses and direct function tests behave as
    they do for normal imports.

    Returns
    -------
    types.ModuleType
        The loaded `coderabbit_install` module.

    Raises
    ------
    ImportError
        If the import specification cannot be created or has no loader.
    """
    spec = importlib.util.spec_from_file_location("coderabbit_install", INSTALLER_PATH)
    if spec is None:
        msg = f"Could not load installer spec from {INSTALLER_PATH}"
        raise ImportError(msg)
    module = importlib.util.module_from_spec(spec)
    if spec.loader is None:
        msg = f"Installer spec has no loader for {INSTALLER_PATH}"
        raise ImportError(msg)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return module


def loaded_installer_sibling(module_name: str) -> types.ModuleType:
    """Return a sibling module imported by the loaded installer.

    Parameters
    ----------
    module_name : str
        Exact module name or a dotted module name ending in
        ``.{module_name}``.

    Returns
    -------
    types.ModuleType
        Previously loaded installer sibling module named ``module_name``.

    Raises
    ------
    AssertionError
        If the requested sibling has not been loaded.

    Examples
    --------
    The module is the one the collection loaded, so its name carries the full
    collection path; the example asserts the part that identifies it.

    >>> module = loaded_installer_sibling("coderabbit_install_http")
    >>> module.__name__.endswith("coderabbit_install_http")
    True
    """
    module = next(
        (
            loaded_module
            for loaded_name, loaded_module in sys.modules.items()
            if loaded_name.endswith(f".{module_name}") or loaded_name == module_name
        ),
        None,
    )
    if module is None:
        msg = f"Installer sibling module was not loaded: {module_name}"
        raise AssertionError(msg)
    return module


def run_installer(
    tmp_path: Path,
    release_root: Path,
    env_overrides: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the checked-in Python installer against a local release fixture.

    The helper builds the same environment contract that the Ansible role
    passes to the installer, overriding the download URL to point at a local
    release fixture and keeping colour disabled for stable assertions.

    Parameters
    ----------
    tmp_path
        Temporary directory used as the installer working directory and fake
        home directory.
    release_root
        Directory containing the local release fixture served through a
        `file://` URL.
    env_overrides
        Optional environment variables merged into the default installer
        environment.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The completed installer subprocess with captured text output.

    Notes
    -----
    The subprocess uses a 30-second timeout and `check=False` so tests can
    assert on both success and failure behaviour.
    """
    env = {
        "CODERABBIT_DOWNLOAD_RETRIES": "1",
        "CODERABBIT_DOWNLOAD_URL": release_root.as_uri(),
        "CODERABBIT_INSTALL_DIR": str(tmp_path / "home/.local/bin"),
        "HOME": str(tmp_path / "home"),
        "NO_COLOR": "1",
        "PATH": "/usr/bin:/bin",
        "PYTHONPATH": str(REPO_ROOT / "ansible"),
    }
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - test command uses repository constants.
        [sys.executable, str(INSTALLER_PATH)],
        cwd=tmp_path,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )


def assert_installer_failure(
    result: subprocess.CompletedProcess[str],
    expected_fragments: cabc.Sequence[str],
    context: str,
) -> None:
    """Assert an installer subprocess failed and logged expected diagnostics.

    Parameters
    ----------
    result
        Completed installer subprocess to inspect.
    expected_fragments
        Substrings that must all appear in `result.stderr`.
    context
        Description prefixed to the assertion failure message, naming the
        diagnostics that were expected.

    Notes
    -----
    Asserts `result.returncode != 0` first, then that every fragment in
    `expected_fragments` is present in `result.stderr`.
    """
    assert result.returncode != 0, (  # ruff: ignore[assert] - test helper assertion
        result.stdout + result.stderr
    )
    missing_fragments = tuple(
        fragment for fragment in expected_fragments if fragment not in result.stderr
    )
    assert not missing_fragments, (  # ruff: ignore[assert] - test helper assertion
        f"{context}: {missing_fragments!r}"
    )
