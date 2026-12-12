"""Input-validation and argument-forwarding tests for the Playwright wrapper."""

import subprocess
from pathlib import Path

import pytest
from test_playwright_wrapper_test_utils import (
    _wrapper_environment,
    _write_executable,
    require_wrapper_runtime,
    run_wrapper,
)


@pytest.fixture(autouse=True)
def _require_wrapper_runtime() -> None:
    """Skip runtime tests when the wrapper's shell dependencies are absent."""
    require_wrapper_runtime()


_INVOCATION_BOUNDARY = "-- invocation --"

# The strict fake Podman records every argument of a `run` invocation, one
# record per argument, before validating that the bootstrap starts with the
# inner bash (and the serve step with npx), and only then executes the recorded
# command. An unexpected top-level command or inner shape fails with
# diagnostics instead of being ignored.
_STRICT_PODMAN = (
    "#!/usr/bin/env bash\n"
    "set -euo pipefail\n"
    "record() {\n"
    '  printf \'%s\\n\' "$@" >> "${PODMAN_ARGV_LOG}"\n'
    '  printf \'%s\\n\' "-- invocation --" >> "${PODMAN_ARGV_LOG}"\n'
    "}\n"
    'case "${1-}" in\n'
    "  image) exit 0 ;;\n"
    "  run)\n"
    "    shift\n"
    '    record "$@"\n'
    "    is_serve=0\n"
    '    for argument in "$@"; do [[ "${argument}" == "-i" ]] && is_serve=1; done\n'
    '    image="${PW_MCP_IMAGE:-mcr.microsoft.com/playwright:latest}"\n'
    '    while [[ $# -gt 0 && "$1" != "${image}" ]]; do shift; done\n'
    "    if [[ $# -eq 0 ]]; then\n"
    '      echo "fake podman: run did not reference image ${image}" 1>&2\n'
    "      exit 2\n"
    "    fi\n"
    "    shift\n"
    '    if [[ "${is_serve}" -eq 1 ]]; then\n'
    '      if [[ "${1-}" != "npx" ]]; then\n'
    '        echo "fake podman: serve run must start npx, got ${1-}" 1>&2\n'
    "        exit 2\n"
    "      fi\n"
    '    elif [[ "${1-}" != "bash" || "${2-}" != "-lc" ]]; then\n'
    '      echo "fake podman: bootstrap run must start bash -lc, got ${1-} ${2-}" 1>&2\n'
    "      exit 2\n"
    "    else\n"
    "      # Host login profiles do not belong to the simulated container.\n"
    '      exec bash -c "${@:3}"\n'
    "    fi\n"
    '    exec "$@"\n'
    "    ;;\n"
    "  *)\n"
    '    echo "fake podman: unexpected command ${1-}" 1>&2\n'
    "    exit 2\n"
    "    ;;\n"
    "esac\n"
)

_PACKAGE_STUB = (
    "#!/usr/bin/env bash\n"
    "set -euo pipefail\n"
    'printf \'%s\\n\' "$@" >> "${PACKAGE_ARGV_LOG}"\n'
    'printf \'%s\\n\' "-- invocation --" >> "${PACKAGE_ARGV_LOG}"\n'
)


def _recorded_invocations(path: Path) -> list[list[str]]:
    """Return each recorded Podman invocation as its own argument list.

    Returns
    -------
    list[list[str]]
        One argument list per recorded invocation, in recording order.
    """
    invocations: list[list[str]] = []
    current: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line == _INVOCATION_BOUNDARY:
            invocations.append(current)
            current = []
        else:
            current.append(line)
    if current:
        invocations.append(current)
    return invocations


def _assert_payload_intact(
    invocations: list[list[str]], payload: str, sentinel: Path
) -> None:
    """Assert the payload reached each invocation as exactly one argument.

    Parameters
    ----------
    invocations : list[list[str]]
        Recorded argument lists, one per invocation.
    payload : str
        Complete malicious package specification.
    sentinel : Path
        Path the payload would create if it were executed as shell code.
    """
    carrying = [arguments for arguments in invocations if payload in arguments]
    assert len(carrying) == 2, (
        "the package spec must reach the bootstrap and serve runs intact"
    )
    for arguments in carrying:
        assert arguments.count(payload) == 1, (
            "the complete package spec must be exactly one argument"
        )
    fragments = [
        argument
        for arguments in invocations
        for argument in arguments
        if argument != payload and ("touch" in argument or str(sentinel) in argument)
    ]
    assert not fragments, f"package spec was split into separate arguments: {fragments}"


def _write_strict_injection_podman(bin_dir: Path) -> None:
    """Install the strict fake Podman that validates every invocation."""
    _write_executable(bin_dir / "podman", _STRICT_PODMAN)


def _write_recording_package_stubs(bin_dir: Path) -> None:
    """Install npm and npx stubs that record every argument they receive."""
    for stub in ("npm", "npx"):
        _write_executable(bin_dir / stub, _PACKAGE_STUB)


def _assert_wrapper_rejected_injection(
    result: subprocess.CompletedProcess[str], sentinel: Path
) -> None:
    """Assert the wrapper succeeded without executing the injected payload."""
    assert result.returncode == 0, f"wrapper stderr was:\n{result.stderr}"
    assert not sentinel.exists(), f"injected package created {sentinel}"


def _assert_podman_preserved_package_argument(
    podman_argv_log: Path, payload: str, sentinel: Path
) -> None:
    """Assert Podman saw the payload as one inert argument of each run."""
    invocations = _recorded_invocations(podman_argv_log)
    assert any("bash" in arguments for arguments in invocations), (
        "the inner bash bootstrap invocation was never observed"
    )
    _assert_payload_intact(invocations, payload, sentinel)


def _assert_package_manager_received_package(
    package_argv_log: Path, payload: str
) -> None:
    """Assert a package-manager invocation received the complete payload."""
    delivered = _recorded_invocations(package_argv_log)
    assert any(payload in arguments for arguments in delivered), (
        "the inner package manager never received the intact package spec"
    )


def test_wrapper_bootstrap_input_resists_shell_injection(tmp_path: Path) -> None:
    """A package argument must reach the inner shell as data, not code."""
    sentinel = tmp_path / "PWNED"
    # The wrapper's own comments name `x; rm -rf ~` as the threat shape: a
    # command separator that executes if the spec is ever interpolated into a
    # shell string. It must instead stay one inert argument.
    malicious = f"x; touch {sentinel}; #"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    login_home = tmp_path / "login-home"
    login_home.mkdir()
    (login_home / ".bash_profile").write_text(
        'export PATH="${WRAPPER_TEST_BIN_DIR}:${PATH}"\n',
        encoding="utf-8",
    )
    (login_home / ".bashrc").write_text("", encoding="utf-8")
    podman_argv_log = tmp_path / "podman-argv.log"
    package_argv_log = tmp_path / "package-argv.log"
    _write_strict_injection_podman(bin_dir)
    _write_recording_package_stubs(bin_dir)
    result = run_wrapper(
        _wrapper_environment(
            tmp_path,
            bin_dir,
            PODMAN_ARGV_LOG=str(podman_argv_log),
            PACKAGE_ARGV_LOG=str(package_argv_log),
            PW_MCP_PACKAGE=malicious,
            HOME=str(login_home),
            WRAPPER_TEST_BIN_DIR=str(bin_dir),
        )
    )

    _assert_wrapper_rejected_injection(result, sentinel)
    _assert_podman_preserved_package_argument(podman_argv_log, malicious, sentinel)
    _assert_package_manager_received_package(package_argv_log, malicious)


def test_wrapper_shares_host_network_for_local_app_automation(tmp_path: Path) -> None:
    """Wrapper execution must join the host network namespace."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    argv_log = tmp_path / "podman-argv"
    fake_podman = bin_dir / "podman"
    fake_podman.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'case "$1" in\n'
        "  image) exit 0 ;;\n"
        '  run) printf \'%s\\n\' "$@" > "${PODMAN_ARGV_LOG}" ;;\n'
        '  *) echo "fake podman: unexpected ${*}" 1>&2; exit 2 ;;\n'
        "esac\n",
        encoding="utf-8",
    )
    fake_podman.chmod(0o755)

    result = run_wrapper(
        _wrapper_environment(
            tmp_path,
            bin_dir,
            PODMAN_ARGV_LOG=str(argv_log),
            PW_MCP_PACKAGE="",
        )
    )

    assert result.returncode == 0, f"wrapper stderr was:\n{result.stderr}"
    assert "--network=host" in argv_log.read_text(encoding="utf-8").splitlines(), (
        "wrapper must pass --network=host for host-bound development services"
    )


def test_wrapper_honours_explicitly_empty_package(tmp_path: Path) -> None:
    """An explicitly empty package must execute the image entrypoint directly."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    argv_log = tmp_path / "podman-argv.log"
    command_log = tmp_path / "commands.log"
    _write_executable(
        bin_dir / "podman",
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'case "$1" in\n'
        "  image) exit 0 ;;\n"
        '  run) printf "%s\\n" "$@" > "${PODMAN_ARGV_LOG}" ;;\n'
        '  *) echo "fake podman: unexpected ${*}" 1>&2; exit 2 ;;\n'
        "esac\n",
    )
    for command in ("npm", "npx"):
        _write_executable(
            bin_dir / command,
            "#!/usr/bin/env bash\n"
            'printf "%s %s\\n" "$(basename "$0")" "$*" >> "${COMMAND_LOG}"\n',
        )

    result = run_wrapper(
        _wrapper_environment(
            tmp_path,
            bin_dir,
            PW_MCP_PACKAGE="",
            PODMAN_ARGV_LOG=str(argv_log),
            COMMAND_LOG=str(command_log),
        ),
        timeout=5,
    )

    assert result.returncode == 0, f"wrapper stderr was:\n{result.stderr}"
    arguments = argv_log.read_text(encoding="utf-8").splitlines()
    image_index = arguments.index("mcr.microsoft.com/playwright:latest")
    assert arguments[image_index + 1] == "--headless", (
        f"empty package must run the image entrypoint, got {arguments!r}"
    )
    recorded_commands = (
        command_log.read_text(encoding="utf-8") if command_log.exists() else ""
    )
    assert "npx" not in arguments and "npx" not in recorded_commands, (
        f"empty package must not invoke npx; args={arguments!r} commands={recorded_commands!r}"
    )
    assert "npm install" not in recorded_commands, (
        f"empty package must not install npm dependencies; commands={recorded_commands!r}"
    )
    assert "@playwright/mcp@latest" not in arguments, (
        f"empty package must not forward the package specifier; args={arguments!r}"
    )


def test_wrapper_reports_image_pull_failure_without_serving(tmp_path: Path) -> None:
    """A failed image pull must preserve diagnostics and skip later commands."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    command_log = tmp_path / "podman-commands.log"
    _write_executable(
        bin_dir / "podman",
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'printf "%s\\n" "$1" >> "${PODMAN_COMMAND_LOG}"\n'
        'case "$1" in\n'
        "  image) exit 1 ;;\n"
        "  pull) echo 'controlled pull diagnostic' 1>&2; exit 24 ;;\n"
        "  run) exit 0 ;;\n"
        '  *) echo "fake podman: unexpected ${*}" 1>&2; exit 2 ;;\n'
        "esac\n",
    )

    result = run_wrapper(
        _wrapper_environment(
            tmp_path,
            bin_dir,
            PW_MCP_PACKAGE="@playwright/mcp@latest",
            PODMAN_COMMAND_LOG=str(command_log),
        ),
        timeout=5,
    )

    assert result.returncode != 0, "image pull failure must fail the wrapper"
    assert "controlled pull diagnostic" in result.stderr, (
        f"pull diagnostic must reach stderr; stderr={result.stderr!r}"
    )
    assert "command failed at line" in result.stderr, (
        f"ERR trap diagnostic must reach stderr; stderr={result.stderr!r}"
    )
    assert not result.stdout, (
        f"pull failure must not write stdout; got {result.stdout!r}"
    )
    assert command_log.read_text(encoding="utf-8").splitlines() == ["image", "pull"], (
        "bootstrap installation and serve commands must not run after pull failure"
    )


@pytest.mark.parametrize(
    ("variable", "value", "diagnostic"),
    [
        ("PW_MCP_BROWSER", "netscape", "unsupported PW_MCP_BROWSER"),
        ("PW_PROFILE_MODE", "unsupported", "unsupported PW_PROFILE_MODE"),
    ],
)
def test_wrapper_rejects_unsupported_setting_before_podman(
    tmp_path: Path, variable: str, value: str, diagnostic: str
) -> None:
    """An unsupported browser or profile mode must fail before Podman runs."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    invocation_log = tmp_path / "podman-invocations.log"
    _write_executable(
        bin_dir / "podman",
        "#!/usr/bin/env bash\n"
        'printf "podman invoked\\n" >> "${PODMAN_INVOCATION_LOG}"\n'
        "exit 0\n",
    )

    result = run_wrapper(
        _wrapper_environment(
            tmp_path,
            bin_dir,
            PODMAN_INVOCATION_LOG=str(invocation_log),
            **{variable: value},
        ),
        timeout=5,
    )

    assert result.returncode != 0, f"{variable} must fail the wrapper"
    assert diagnostic in result.stderr, (
        f"invalid {variable} diagnostic must identify the setting; "
        f"stderr={result.stderr!r}"
    )
    assert not result.stdout, (
        f"invalid {variable} must not write stdout; got {result.stdout!r}"
    )
    assert not invocation_log.exists(), (
        f"invalid {variable} must fail before invoking fake Podman"
    )
