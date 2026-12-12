"""Environment contract tests for the CodeRabbit CLI installer.

The installer reads its download source, install directory, and timeouts from
the environment. These tests execute the checked-in installer against local
release fixtures and assert how those variables, including relative and
unresolved install paths, change observable behaviour.
"""

import os
import stat
import subprocess
import sys
import threading
import time
from contextlib import suppress
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from coderabbit_installer_test_utils import (
    INSTALLER_PATH,
    assert_installer_failure,
    run_installer,
    write_default_release_fixture,
    write_release_fixture,
)

UNRESOLVED_HOME_ERROR = "Could not resolve home directory for user"


def test_installer_runs_directly_without_pythonpath(tmp_path: Path) -> None:
    """Resolve collection imports when invoked from module_utils directly."""
    release_root = tmp_path / "releases"
    install_dir = tmp_path / "bin"
    write_default_release_fixture(release_root)
    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("CODERABBIT_")
    }
    environment.pop("PYTHONPATH", None)
    environment.update({
        "CODERABBIT_DOWNLOAD_URL": release_root.as_uri(),
        "CODERABBIT_INSTALL_DIR": str(install_dir),
        "NO_COLOR": "1",
    })

    result = subprocess.run(
        [sys.executable, str(INSTALLER_PATH)],
        cwd=INSTALLER_PATH.parent,
        capture_output=True,
        check=False,
        encoding="utf-8",
        env=environment,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert (install_dir / "coderabbit").is_file(), (
        "direct installer execution did not publish the CodeRabbit binary"
    )


def test_installer_uses_explicit_version_without_latest_lookup(
    tmp_path: Path,
) -> None:
    """CODERABBIT_VERSION must use the versioned archive path directly."""
    release_root = tmp_path / "releases"
    version = "v1.2.3-explicit"
    write_release_fixture(
        release_root,
        version=version,
        executable_mode=stat.S_IXUSR,
        script=(
            "#!/usr/bin/env sh\n"
            'if [ "${1:-}" = "-V" ]; then\n'
            "  printf 'coderabbit 1.2.3-explicit\\n'\n"
            "  exit 0\n"
            "fi\n"
            "printf 'fake coderabbit explicit\\n'\n"
        ),
    )
    (release_root / "latest" / "VERSION").unlink()

    result = run_installer(
        tmp_path,
        release_root,
        {"CODERABBIT_VERSION": version},
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"Version: {version} (from CODERABBIT_VERSION)" in result.stderr, (
        "Assertion condition failed"
    )
    assert "Failed to read version information" not in result.stderr, (
        "Assertion condition failed"
    )
    assert "Failed to fetch version information" not in result.stderr, (
        "Assertion condition failed"
    )


def test_installer_applies_custom_download_timeout(tmp_path: Path) -> None:
    """CODERABBIT_DOWNLOAD_TIMEOUT must bound installer HTTP downloads."""
    release_root = tmp_path / "releases"
    write_default_release_fixture(release_root)

    class SlowHandler(SimpleHTTPRequestHandler):
        """Delay responses long enough for the installer timeout to fire."""

        def do_GET(self) -> None:
            """Serve the release fixture after a deterministic delay."""
            time.sleep(0.2)
            with suppress(BrokenPipeError, ConnectionResetError):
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
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = run_installer(
            tmp_path,
            release_root,
            {
                "CODERABBIT_DOWNLOAD_RETRIES": "1",
                "CODERABBIT_DOWNLOAD_TIMEOUT": "0.001",
                "CODERABBIT_DOWNLOAD_URL": f"http://127.0.0.1:{server.server_port}",
            },
        )
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    assert_installer_failure(
        result,
        ("download timed out", "stage=download", "level=error"),
        "download timeout is missing diagnostics",
    )


def test_installer_accepts_relative_install_dir(tmp_path: Path) -> None:
    """Installer must create a valid sibling alias for relative install dirs."""
    release_root = tmp_path / "releases"
    install_dir = tmp_path / "bin"
    write_default_release_fixture(release_root)

    result = run_installer(tmp_path, release_root, {"CODERABBIT_INSTALL_DIR": "bin"})
    install_path = install_dir / "coderabbit"
    alias_path = install_dir / "cr"

    assert result.returncode == 0, result.stdout + result.stderr
    assert install_path.is_file(), "Assertion condition failed"
    assert install_path.stat().st_mode & stat.S_IXUSR, "Assertion condition failed"
    assert alias_path.is_symlink(), "Assertion condition failed"
    assert alias_path.readlink() == Path("coderabbit"), "Assertion condition failed"
    assert alias_path.resolve() == install_path, "Assertion condition failed"


def test_installer_uses_default_install_dir_when_env_is_blank(tmp_path: Path) -> None:
    """Blank install-dir env values must preserve shell-style defaulting."""
    release_root = tmp_path / "releases"
    install_dir = tmp_path / "home/.local/bin"
    write_default_release_fixture(release_root)

    result = run_installer(tmp_path, release_root, {"CODERABBIT_INSTALL_DIR": ""})

    assert result.returncode == 0, result.stdout + result.stderr
    assert (install_dir / "coderabbit").is_file(), "Assertion condition failed"
    assert (install_dir / "cr").is_symlink(), "Assertion condition failed"
    assert not (tmp_path / "coderabbit").exists(), "Assertion condition failed"
    assert not (tmp_path / "cr").exists(), "Assertion condition failed"


@pytest.mark.parametrize(
    ("install_dir", "expected_error", "literal_dir"),
    [
        ("~coderabbit_missing_user", UNRESOLVED_HOME_ERROR, "~coderabbit_missing_user"),
        (
            "~coderabbit_missing_user/.local/bin",
            UNRESOLVED_HOME_ERROR,
            "~coderabbit_missing_user",
        ),
        ("~invalid!user/.local/bin", UNRESOLVED_HOME_ERROR, "~invalid!user"),
    ],
)
def test_installer_rejects_unresolved_user_home(
    tmp_path: Path, install_dir: str, expected_error: str, literal_dir: str
) -> None:
    """Installer must fail instead of using literal unresolved ~user paths."""
    release_root = tmp_path / "releases"
    write_default_release_fixture(release_root)

    result = run_installer(
        tmp_path,
        release_root,
        {"CODERABBIT_INSTALL_DIR": install_dir},
    )

    assert result.returncode != 0, "Assertion condition failed"
    assert expected_error in result.stderr, "Assertion condition failed"
    assert not (tmp_path / literal_dir).exists(), "Assertion condition failed"


def test_installer_rejects_file_install_dir(tmp_path: Path) -> None:
    """Installer must fail clearly when install dir points at an existing file."""
    release_root = tmp_path / "releases"
    install_path = tmp_path / "home/.local/bin"
    write_default_release_fixture(release_root)
    install_path.parent.mkdir(parents=True)
    install_path.write_text("not a directory\n", encoding="utf-8")

    result = run_installer(tmp_path, release_root)

    assert_installer_failure(
        result,
        (
            "Install directory path exists but is not a directory",
            "stage=install",
            "level=error",
        ),
        "installation path conflict is missing diagnostics",
    )
