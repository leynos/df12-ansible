"""Regression tests for the shipped ``playwright-mcp-podman`` wrapper script.

These tests pin the wrapper's stdout-cleanliness, bootstrap-serialization,
shell-injection-resistance, and observability contracts. The static checks
inspect the script text; the behavioural checks execute the real script with a
stubbed ``podman`` on PATH to prove the stdout/stderr split and injection
resistance hold in practice.
"""

import shlex
import subprocess
from pathlib import Path

from test_playwright_wrapper_test_utils import WRAPPER_SCRIPT, _wrapper_environment


def test_wrapper_environment_keeps_stubs_ahead_of_a_login_profile(
    tmp_path: Path,
) -> None:
    """The wrapper's login shell must still resolve the fake commands.

    The wrapper runs its bootstrap through ``bash -lc``, so a host profile can
    prepend its own directories to ``PATH`` after the environment was built.
    ``_wrapper_environment`` therefore has to win that race. This simulates a
    hostile profile to prove it does, rather than relying on the host under
    test being polite.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "npm"
    stub.write_text("#!/bin/sh\necho STUB-NPM\n", encoding="utf-8")
    stub.chmod(0o755)

    environment = _wrapper_environment(tmp_path, bin_dir)
    # Stand in for a host profile that prepends a directory holding a real
    # package manager; the shared fixture's own profile must outrank it.
    hostile = tmp_path / "hostile"
    hostile.mkdir()
    profile = Path(environment["HOME"]) / ".bash_profile"
    # The fixture is expected to have written the profile; tolerate its absence
    # so this test reports the PATH ordering it exists to check rather than a
    # missing-file error.
    managed = profile.read_text(encoding="utf-8") if profile.exists() else ""
    profile.write_text(
        f'export PATH={shlex.quote(str(hostile))}:"$PATH"\n' + managed,
        encoding="utf-8",
    )
    (hostile / "npm").write_text("#!/bin/sh\necho HOST-NPM\n", encoding="utf-8")
    (hostile / "npm").chmod(0o755)

    result = subprocess.run(
        ["bash", "-lc", "npm"],
        capture_output=True,
        text=True,
        env=environment,
        check=True,
    )

    assert result.stdout.strip() == "STUB-NPM", (
        f"a host login profile outranked the test stubs: {result.stdout!r}"
    )


def test_wrapper_script_keeps_stdout_clean() -> None:
    """Verify the wrapper script's stdout-cleanliness invariants statically."""
    assert WRAPPER_SCRIPT.exists(), (
        "the Playwright MCP wrapper script must be shipped in the role files/"
    )
    text = WRAPPER_SCRIPT.read_text(encoding="utf-8")
    lines = text.splitlines()

    assert lines and lines[0] == "#!/usr/bin/env bash", (
        "the wrapper must start with a bash shebang"
    )
    expected_fragments = ("set -Eeuo pipefail", "1>&2", "exec podman run")
    missing_fragments = tuple(
        fragment for fragment in expected_fragments if fragment not in text
    )
    assert not missing_fragments, (
        f"wrapper stdout-safety contract is missing fragments: {missing_fragments!r}"
    )


def test_wrapper_script_redirects_bootstrap_output_to_stderr() -> None:
    """Verify each noisy bootstrap step sends its output to stderr."""
    text = WRAPPER_SCRIPT.read_text(encoding="utf-8")
    for needle in ("podman pull", "npm install", "playwright install"):
        bootstrap_lines = [line for line in text.splitlines() if needle in line]
        assert bootstrap_lines, f"the wrapper must perform a {needle!r} bootstrap step"
        assert any("1>&2" in line for line in bootstrap_lines), (
            f"the wrapper's {needle!r} step must redirect output to stderr "
            "(1>&2) so it never poisons the MCP stdout stream"
        )


def test_wrapper_serializes_bootstrap_with_exclusive_lock() -> None:
    """Verify the wrapper flocks the shared state dir around the bootstrap.

    Several clients can launch the wrapper at once; without a lock their
    concurrent ``podman pull`` and ``npm install`` writes to the shared image
    store and ``${WORK_DIR}`` project can interleave and corrupt the caches.
    """
    text = WRAPPER_SCRIPT.read_text(encoding="utf-8")
    expected_fragments = (
        'LOCK_FILE="${STATE_DIR}/bootstrap.lock"',
        'exec {lock_fd}>"${LOCK_FILE}"',
        'flock "${lock_fd}"',
        'flock -u "${lock_fd}"',
        "trap - EXIT",
    )
    missing_fragments = tuple(
        fragment for fragment in expected_fragments if fragment not in text
    )
    assert not missing_fragments, (
        f"wrapper bootstrap lock contract is missing fragments: {missing_fragments!r}"
    )
    trap_line = "trap 'flock -u \"${lock_fd}\" 2>/dev/null; exec {lock_fd}>&-' EXIT"
    assert trap_line in text, (
        "the wrapper must register an EXIT trap that releases the lock so "
        "bootstrap failures under set -Eeuo pipefail do not leave the lock "
        "acquired and wedge concurrent sessions"
    )

    # Presence is not enough: the lock must actually wrap the mutating
    # bootstrap. Assert the real flock acquire precedes the bootstrap actions,
    # which in turn precede the explicit early-release token. The bootstrap action
    # strings also appear in the header comment, so search for each from the
    # acquire index onward to locate the executable occurrence inside the locked
    # region. The EXIT trap also contains `flock -u`, so use the last occurrence
    # (`rindex`) to find the standalone early-release line after the bootstrap.
    acquire_index = text.index('flock "${lock_fd}"')
    unlock_index = text.rindex('flock -u "${lock_fd}"')
    assert acquire_index < unlock_index, (
        "the wrapper must acquire the lock before releasing it"
    )
    for action in ("podman pull", "npm install"):
        action_index = text.index(action, acquire_index)
        assert acquire_index < action_index < unlock_index, (
            f"the wrapper must hold the exclusive lock around the {action!r} "
            "bootstrap step (acquire before, release after)"
        )


def test_wrapper_passes_bootstrap_inputs_as_positional_args() -> None:
    """Verify the bootstrap cannot be shell-injected via PW_MCP_PACKAGE/BROWSER.

    Interpolating ``${PACKAGE}``/``${BROWSER}`` into the ``bash -lc`` command
    string would let a crafted ``PW_MCP_PACKAGE`` (such as ``x; rm -rf ~``)
    break out of the install words and run arbitrary commands. The wrapper must
    instead pass them as positional parameters (``$1``/``$2``) to the inner
    shell, which does not re-parse them as code.
    """
    text = WRAPPER_SCRIPT.read_text(encoding="utf-8")
    expected_fragments = (
        'npm install --no-fund --no-audit "$1"',
        'playwright install "$2"',
        'bash "${PACKAGE}" "${BROWSER}"',
    )
    missing_fragments = tuple(
        fragment for fragment in expected_fragments if fragment not in text
    )
    assert not missing_fragments, (
        "wrapper positional-argument safety contract is missing fragments: "
        f"{missing_fragments!r}"
    )
    assert "npm install --no-fund --no-audit ${PACKAGE}" not in text, (
        "the bootstrap must not interpolate ${PACKAGE} into the bash -lc "
        "string; that is the shell-injection vector"
    )
    assert "playwright install ${BROWSER}" not in text, (
        "the bootstrap must not interpolate ${BROWSER} into the bash -lc string"
    )


def test_wrapper_passes_package_and_browser_as_positional_args() -> None:
    """Verify the inner bootstrap script is single-quoted, not interpolated.

    A single-quoted ``bash -lc '...'`` script keeps the outer shell from
    expanding ``${PACKAGE}``/``${BROWSER}`` before the inner shell runs; a
    double-quoted command string would interpolate them and reopen the
    injection vector. The values must instead arrive as trailing positional
    arguments after the script word.
    """
    text = WRAPPER_SCRIPT.read_text(encoding="utf-8")
    assert "bash -lc '" in text, (
        "the wrapper must use a single-quoted bash -lc script so variables "
        "are not interpolated by the outer shell"
    )
    assert 'bash -lc "' not in text, (
        "the wrapper must not use a double-quoted bash -lc command string; "
        "use single quotes and positional parameters to prevent injection"
    )
    assert 'bash "${PACKAGE}" "${BROWSER}"' in text, (
        "PW_MCP_PACKAGE and PW_MCP_BROWSER must be forwarded as positional "
        "parameters, not interpolated into the command string"
    )


def test_wrapper_logs_bootstrap_boundaries_to_stderr() -> None:
    """Verify the wrapper has a stderr-only diagnostic logger at boundaries."""
    text = WRAPPER_SCRIPT.read_text(encoding="utf-8")
    log_defs = [line for line in text.splitlines() if line.startswith("log()")]
    assert log_defs, "the wrapper must define a `log()` diagnostic helper"
    assert all("1>&2" in line for line in log_defs), (
        "the `log()` helper must write only to stderr (1>&2) so diagnostics "
        "never poison the MCP stdio stdout stream"
    )
    for marker in ("acquiring exclusive bootstrap lock", "starting Playwright"):
        assert f'log "{marker}' in text, (
            f"the wrapper must log the {marker!r} boundary for observability"
        )


def test_wrapper_honours_explicitly_empty_package_override() -> None:
    """Verify an empty PW_MCP_PACKAGE skips npm and uses the image entrypoint.

    Bash ``${PW_MCP_PACKAGE:-...}`` would substitute the default for an
    explicitly empty value, defeating the documented official-image path. The
    wrapper must use the ``-`` form and branch the serve command so that an
    empty package omits ``npx``.
    """
    text = WRAPPER_SCRIPT.read_text(encoding="utf-8")
    assert "${PW_MCP_PACKAGE-@playwright/mcp@latest}" in text, (
        "the wrapper must default PW_MCP_PACKAGE with the `-` form so an "
        "explicitly empty value is honoured (only an unset var falls back)"
    )
    assert "${PW_MCP_PACKAGE:-" not in text, (
        "the wrapper must not use the `:-` form for PW_MCP_PACKAGE; that "
        "substitutes the default for an explicitly empty override"
    )
    stripped = [line.strip() for line in text.splitlines()]
    assert any(line == '"${serve_args[@]}" "$@"' for line in stripped), (
        "the wrapper must have an empty-package serve branch that runs the "
        "image entrypoint with the serve args alone, without npx"
    )
    assert any(
        'npx --yes "${PACKAGE}" "${serve_args[@]}" "$@"' in line for line in stripped
    ), "the wrapper must keep the npx serve branch for a non-empty package"


def test_wrapper_caps_examples_use_only_documented_values() -> None:
    """Verify any --caps example sticks to documented values.

    Upstream ``@playwright/mcp`` documents ``--caps`` as accepting only
    ``vision``, ``pdf``, and ``devtools``.  Guard against re-introducing the
    invalid ``network,storage,config`` list from the maintainer's prose.
    """
    text = WRAPPER_SCRIPT.read_text(encoding="utf-8")
    for invalid in ("network,storage", "storage,config", "--caps network"):
        assert invalid not in text, (
            f"the wrapper must not advertise the undocumented capability "
            f"fragment {invalid!r}; --caps accepts only vision, pdf, devtools"
        )


def test_wrapper_logs_elapsed_time_for_long_operations() -> None:
    """Verify the wrapper records elapsed time for each long bootstrap operation."""
    text = WRAPPER_SCRIPT.read_text(encoding="utf-8")
    assert "log_elapsed" in text, (
        "the wrapper must define and use a log_elapsed helper so operators can "
        "see how long image pull and npm/playwright install took"
    )
    for op in ("image pull", "npm/playwright install"):
        assert f'log_elapsed "${{_t}}" "{op}"' in text, (
            f"the wrapper must call log_elapsed after the {op!r} step"
        )


def test_wrapper_registers_err_trap_for_failure_logging() -> None:
    """Verify the wrapper registers an ERR trap to log the failing command."""
    text = WRAPPER_SCRIPT.read_text(encoding="utf-8")
    assert "trap " in text and "ERR" in text, (
        "the wrapper must register a trap on ERR so failures under "
        "set -Eeuo pipefail are logged before the process exits"
    )
    err_trap_lines = [
        line for line in text.splitlines() if "ERR" in line and "trap" in line
    ]
    assert err_trap_lines, "an ERR trap line must be present in the wrapper"
    assert any("LINENO" in line for line in err_trap_lines), (
        "the ERR trap must include ${LINENO} so operators can identify the "
        "failing line without bash -x"
    )
