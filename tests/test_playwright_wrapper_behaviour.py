"""Behaviour tests for the shipped Playwright MCP wrapper."""

import concurrent.futures as cf
from pathlib import Path

import pytest
from test_playwright_wrapper_test_utils import (
    _completed_wrapper_result,
    _wait_for_markers,
    _wrapper_environment,
    _write_executable,
    require_wrapper_runtime,
    run_wrapper,
)


@pytest.fixture(autouse=True)
def _require_wrapper_runtime() -> None:
    """Skip runtime tests when the wrapper's shell dependencies are absent."""
    require_wrapper_runtime()


def test_wrapper_executes_with_clean_stdout(tmp_path: Path) -> None:
    """Execute the wrapper with a fake Podman and verify stdout separation."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_podman = bin_dir / "podman"
    fake_podman.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'case "$1" in\n'
        "  image) exit 1 ;;\n"
        "  pull) echo 'PULL-CHATTER' 1>&2 ;;\n"
        "  run)\n"
        "    serve=0\n"
        '    for arg in "$@"; do [[ "${arg}" == "-i" ]] && serve=1; done\n'
        '    if [[ "${serve}" -eq 1 ]]; then\n'
        "      echo 'MCP-SERVER-STDOUT'\n"
        "    else\n"
        "      echo 'BOOTSTRAP-CHATTER' 1>&2\n"
        "    fi\n"
        "    ;;\n"
        '  *) echo "fake podman: unexpected ${*}" 1>&2; exit 2 ;;\n'
        "esac\n",
        encoding="utf-8",
    )
    fake_podman.chmod(0o755)

    result = run_wrapper(
        _wrapper_environment(
            tmp_path,
            bin_dir,
            PW_MCP_PACKAGE="@playwright/mcp@latest",
        )
    )

    assert result.returncode == 0, f"wrapper stderr was:\n{result.stderr}"
    assert result.stdout.strip() == "MCP-SERVER-STDOUT", (
        f"only the MCP server may use stdout, got {result.stdout!r}"
    )
    assert "PULL-CHATTER" in result.stderr and "BOOTSTRAP-CHATTER" in result.stderr, (
        "image pull and install chatter must be emitted on stderr"
    )


def test_wrapper_bootstrap_failure_releases_shared_lock(tmp_path: Path) -> None:
    """A failed bootstrap must not block a later wrapper execution."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_podman = bin_dir / "podman"
    _write_executable(
        fake_podman,
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'case "$1" in\n'
        "  image) exit 0 ;;\n"
        "  run)\n"
        '    for argument in "$@"; do [[ "${argument}" == "-i" ]] && exit 0; done\n'
        "    echo 'controlled bootstrap failure' 1>&2\n"
        "    exit 23\n"
        "    ;;\n"
        '  *) echo "fake podman: unexpected ${*}" 1>&2; exit 2 ;;\n'
        "esac\n",
    )
    state_dir = tmp_path / "shared-state"
    environment = _wrapper_environment(
        tmp_path,
        bin_dir,
        PW_MCP_STATE_DIR=str(state_dir),
        PW_MCP_PACKAGE="@playwright/mcp@latest",
    )

    first_result = run_wrapper(environment, timeout=5)

    assert first_result.returncode != 0, "bootstrap failure must fail the wrapper"
    serve_log = tmp_path / "serve.log"
    _write_executable(
        fake_podman,
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'case "$1" in\n'
        "  image) exit 0 ;;\n"
        "  run)\n"
        '    for argument in "$@"; do\n'
        '      if [[ "${argument}" == "-i" ]]; then printf "serve\\n" >> "${SERVE_LOG}"; fi\n'
        "    done\n"
        "    ;;\n"
        '  *) echo "fake podman: unexpected ${*}" 1>&2; exit 2 ;;\n'
        "esac\n",
    )

    second_result = run_wrapper({**environment, "SERVE_LOG": str(serve_log)}, timeout=5)

    assert second_result.returncode == 0, (
        "a later wrapper must complete after bootstrap failure: "
        f"stdout={second_result.stdout!r} stderr={second_result.stderr!r}"
    )
    assert serve_log.read_text(encoding="utf-8").splitlines() == ["serve"], (
        "a later wrapper must reach the serve command after the shared lock is released"
    )


def _write_serialized_bootstrap_podman(path: Path) -> None:
    """Write a fake Podman command that blocks each bootstrap operation."""
    _write_executable(
        path,
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'case "$1" in\n'
        "  image) exit 0 ;;\n"
        "  run)\n"
        "    is_serve=0\n"
        '    for argument in "$@"; do [[ "${argument}" == "-i" ]] && is_serve=1; done\n'
        '    [[ "${is_serve}" -eq 1 ]] && exit 0\n'
        '    printf "%s-start\\n" "${WRAPPER_INSTANCE}" >> "${BOOTSTRAP_MARKER_LOG}"\n'
        "    for ((attempt = 0; attempt < 500; attempt += 1)); do\n"
        '      [[ -e "${BOOTSTRAP_RELEASE}" ]] && break\n'
        "      sleep 0.01\n"
        "    done\n"
        '    [[ -e "${BOOTSTRAP_RELEASE}" ]] || exit 3\n'
        '    printf "%s-end\\n" "${WRAPPER_INSTANCE}" >> "${BOOTSTRAP_MARKER_LOG}"\n'
        "    ;;\n"
        '  *) echo "fake podman: unexpected ${*}" 1>&2; exit 2 ;;\n'
        "esac\n",
    )


def test_concurrent_wrapper_processes_serialize_bootstrap(tmp_path: Path) -> None:
    """Concurrent wrapper processes must hold one shared bootstrap lock in turn."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker_log = tmp_path / "bootstrap-markers.log"
    release = tmp_path / "release-bootstrap"
    _write_serialized_bootstrap_podman(bin_dir / "podman")
    state_dir = tmp_path / "shared-state"
    common_environment = _wrapper_environment(
        tmp_path,
        bin_dir,
        PW_MCP_STATE_DIR=str(state_dir),
        PW_MCP_PACKAGE="@playwright/mcp@latest",
        BOOTSTRAP_MARKER_LOG=str(marker_log),
        BOOTSTRAP_RELEASE=str(release),
    )
    with cf.ThreadPoolExecutor(max_workers=2) as executor:
        first_future = executor.submit(
            run_wrapper,
            {**common_environment, "WRAPPER_INSTANCE": "first"},
            timeout=5,
        )
        second_future = executor.submit(
            run_wrapper,
            {**common_environment, "WRAPPER_INSTANCE": "second"},
            timeout=5,
        )
        _wait_for_markers(marker_log, 1)
        release.touch()
        first_result = _completed_wrapper_result(first_future, "first")
        second_result = _completed_wrapper_result(second_future, "second")

    assert first_result.returncode == 0, (
        f"first wrapper failed: stdout={first_result.stdout!r} stderr={first_result.stderr!r}"
    )
    assert second_result.returncode == 0, (
        f"second wrapper failed: stdout={second_result.stdout!r} stderr={second_result.stderr!r}"
    )
    markers = _wait_for_markers(marker_log, 4)
    assert markers in {
        ("first-start", "first-end", "second-start", "second-end"),
        ("second-start", "second-end", "first-start", "first-end"),
    }, f"bootstrap markers must not interleave; observed={markers!r}"
    lock_path = state_dir / "bootstrap.lock"
    expected_lock_message = f"acquiring exclusive bootstrap lock at {lock_path}"
    assert expected_lock_message in first_result.stderr, (
        f"first wrapper must use shared lock {lock_path}; stderr={first_result.stderr!r}"
    )
    assert expected_lock_message in second_result.stderr, (
        f"second wrapper must use shared lock {lock_path}; stderr={second_result.stderr!r}"
    )
