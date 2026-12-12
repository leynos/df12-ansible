"""Behavioural coverage of the Makefile's parse-time Molecule toolchain guards.

The guards on ``MOLECULE_TOOLCHAIN_EXTRA`` and ``MOLECULE_PLUGINS_EXTRA`` are
immediate assignments that call ``$(error ...)``, so they fire while ``make``
parses the Makefile. That matters because a guard placed inside a recipe would
slip past ``make --dry-run``: the dry run echoes recipe lines without running
them. These tests therefore drive ``make -n test-podman`` and require the
refusal to arrive before a single recipe line is echoed, which distinguishes a
parse-time refusal from a recipe failure.
"""

from __future__ import annotations

import collections.abc as cabc
import os
import string
import subprocess
from pathlib import Path

import pytest
from coderabbit_cli_test_utils import REPO_ROOT
from hypothesis import given, settings
from hypothesis import strategies as st

_TIMEOUT_SECONDS = 60
_ERROR_MARKER = "*** "
_SCRUBBED_VARIABLES = frozenset({"MAKEFLAGS", "MAKEOVERRIDES"})


def _clean_environment() -> dict[str, str]:
    """Return the inherited environment without make or Molecule settings."""
    return {
        name: value
        for name, value in os.environ.items()
        if name not in _SCRUBBED_VARIABLES and not name.startswith("MOLECULE_")
    }


def _make_dry_run(
    *overrides: str,
    env: dict[str, str] | None = None,
    target: str = "test-podman",
) -> subprocess.CompletedProcess[str]:
    """Run ``make -n`` for *target* with command-line overrides and extra env."""
    environment = _clean_environment()
    environment.update(env or {})
    return subprocess.run(
        ["make", "--no-print-directory", "-n", target, *overrides],
        cwd=REPO_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=_TIMEOUT_SECONDS,
    )


def _assert_parse_time_refusal(
    result: subprocess.CompletedProcess[str], diagnostic: str
) -> None:
    """Assert a non-zero exit with the diagnostic and no echoed recipe line."""
    assert result.returncode != 0, "make accepted a configuration the guard refuses"
    assert diagnostic in result.stderr, (
        f"expected {diagnostic!r} in stderr, got: {result.stderr!r}"
    )
    assert _ERROR_MARKER in result.stderr, (
        f"stderr lacks make's error marker: {result.stderr!r}"
    )
    assert not result.stdout, (
        f"recipe lines were echoed, so the refusal was not at parse time: "
        f"{result.stdout!r}"
    )


@pytest.mark.parametrize(
    ("overrides", "diagnostic"),
    [
        pytest.param(
            ("MOLECULE_DRIVER=lxc",),
            "is not a driver extra",
            id="unsupported-driver",
        ),
        pytest.param(
            ("MOLECULE_DRIVER=podman", "MOLECULE_TOOLCHAIN_EXTRA=docker"),
            "disagrees with",
            id="mismatched-extra",
        ),
        pytest.param(
            ("MOLECULE_PLUGINS_EXTRA=molecule-plugins[podman]",),
            "is retired",
            id="retired-variable",
        ),
    ],
)
def test_bad_configuration_is_refused_at_parse_time(
    overrides: tuple[str, ...], diagnostic: str
) -> None:
    """Each bad configuration stops make before any recipe line is echoed."""
    _assert_parse_time_refusal(_make_dry_run(*overrides), diagnostic)


@pytest.mark.parametrize("driver", ["podman", "docker"])
def test_supported_driver_passes_the_guards(driver: str) -> None:
    """Both supported drivers dry-run cleanly, so refusals come from the guard."""
    result = _make_dry_run(f"MOLECULE_DRIVER={driver}")
    assert result.returncode == 0, f"driver {driver!r} was refused: {result.stderr!r}"


def test_retired_variable_is_refused_from_the_environment() -> None:
    """An environment-supplied retired override is refused like a flag."""
    result = _make_dry_run(env={"MOLECULE_PLUGINS_EXTRA": "molecule-plugins[podman]"})
    _assert_parse_time_refusal(result, "is retired")


def test_empty_retired_variable_is_treated_as_absent() -> None:
    """An explicitly empty retired override is the same as leaving it unset."""
    result = _make_dry_run("MOLECULE_PLUGINS_EXTRA=")
    assert result.returncode == 0, (
        f"empty MOLECULE_PLUGINS_EXTRA was refused: {result.stderr!r}"
    )


@pytest.mark.parametrize("target", ["molecule", "test-podman"])
def test_command_line_ephemeral_directory_is_refused_at_parse_time(
    tmp_path: Path, target: str
) -> None:
    """The scheduler owns each worker's state directory, so refuse an override."""
    result = _make_dry_run(
        f"MOLECULE_EPHEMERAL_DIRECTORY={tmp_path / 'foreign-state'}", target=target
    )

    _assert_parse_time_refusal(result, "owned by the Molecule scheduler")


def test_environment_ephemeral_directory_is_accepted(tmp_path: Path) -> None:
    """The scheduler supplies the state directory through the environment."""
    result = _make_dry_run(
        env={"MOLECULE_EPHEMERAL_DIRECTORY": str(tmp_path / "worker-state")}
    )

    assert result.returncode == 0, (
        f"an environment-supplied state directory was refused: {result.stderr!r}"
    )


@pytest.mark.parametrize(
    "target",
    ["molecule-profile", "molecule-scenario-shellcheck-rocky10"],
)
def test_other_goals_keep_their_ephemeral_directory_override(
    tmp_path: Path, target: str
) -> None:
    """Reporting and direct private targets are not scheduler entry points."""
    result = _make_dry_run(
        f"MOLECULE_EPHEMERAL_DIRECTORY={tmp_path / 'foreign-state'}", target=target
    )

    assert result.returncode == 0, (
        f"{target} must keep accepting the override: {result.stderr!r}"
    )


def test_scheduler_owned_private_target_refuses_a_command_line_state_directory(
    tmp_path: Path,
) -> None:
    """A private target the scheduler started must not inherit foreign state."""
    result = _make_dry_run(
        "MOLECULE_SCHEDULER_OWNS_CLEANUP=1",
        f"MOLECULE_EPHEMERAL_DIRECTORY={tmp_path / 'foreign-state'}",
        target="molecule-scenario-shellcheck-rocky10",
    )

    _assert_parse_time_refusal(result, "owned by the Molecule scheduler")


def test_scheduler_owned_private_target_accepts_the_environment_state_directory(
    tmp_path: Path,
) -> None:
    """The scheduler supplies a private target's state through the environment."""
    result = _make_dry_run(
        "MOLECULE_SCHEDULER_OWNS_CLEANUP=1",
        env={"MOLECULE_EPHEMERAL_DIRECTORY": str(tmp_path / "worker-state")},
        target="molecule-scenario-shellcheck-rocky10",
    )

    assert result.returncode == 0, (
        f"the scheduler's own state directory was refused: {result.stderr!r}"
    )


# Recipes interpolate the run identity into shell text, so the Makefile refuses
# anything the scheduler could not have produced before a recipe is expanded.
_SUFFIX_DIAGNOSTIC = "MOLECULE_INSTANCE_SUFFIX may contain only letters"
_SUPPORTED_SUFFIXES = [
    pytest.param("", id="empty"),
    pytest.param("a.b_c-D9", id="supported-punctuation"),
    pytest.param("0123456789012345678901234567890123456789", id="forty-characters"),
]
_UNSAFE_SUFFIXES = [
    pytest.param('run"; touch marker #', id="quote-and-command"),
    pytest.param("run suffix", id="whitespace"),
    pytest.param("run;run", id="command-separator"),
    pytest.param("run\nrun", id="embedded-newline"),
    pytest.param("../run", id="parent-directory"),
    pytest.param("$(error boom)", id="make-function"),
    pytest.param("run$X", id="dollar-sign"),
]
# The identity also names a directory under the log root. These values use only
# permitted characters, yet as whole components they would leave that root.
_ESCAPE_DIAGNOSTIC = "must name a single path component"
_ESCAPING_SUFFIXES = [
    pytest.param(".", id="current-directory"),
    pytest.param("..", id="parent-directory"),
]


def _invoke_with_command_line_identity(
    suffix: str,
) -> subprocess.CompletedProcess[str]:
    """Ask make to run with *suffix* assigned on its command line."""
    return _make_dry_run(f"MOLECULE_INSTANCE_SUFFIX={suffix}")


def _invoke_with_environment_identity(
    suffix: str,
) -> subprocess.CompletedProcess[str]:
    """Ask make to run with *suffix* exported in its environment."""
    return _make_dry_run(env={"MOLECULE_INSTANCE_SUFFIX": suffix})


_SUFFIX_INPUT_ROUTES = [
    pytest.param(_invoke_with_command_line_identity, id="command-line"),
    pytest.param(_invoke_with_environment_identity, id="environment"),
]
# The property below drives one make process per example, so its budget is
# small and its deadline is off: each example pays for a full Makefile parse
# and a child shell. NUL cannot appear in an environment variable at all, so
# the strategy excludes it rather than failing inside ``subprocess``.
_SUFFIX_ALPHABET = frozenset(string.ascii_letters + string.digits + "._-")
_RESERVED_SUFFIXES = frozenset({".", ".."})
_GENERATED_SUFFIXES = st.one_of(
    st.text(max_size=45).filter(lambda value: "\x00" not in value),
    # Uniform text almost never lands on the boundary values, so bias the
    # generator towards the shortest strings built from the permitted
    # punctuation and name the reserved components outright.
    st.text(alphabet="._-", max_size=3),
    st.sampled_from([".", "..", "...", "", "run", "run-run"]),
)
_ANY_SUFFIX_DIAGNOSTIC = "MOLECULE_INSTANCE_SUFFIX "


@pytest.mark.parametrize("target", ["molecule", "test-podman"])
@pytest.mark.parametrize("suffix", _SUPPORTED_SUFFIXES)
def test_supported_run_identity_is_accepted(target: str, suffix: str) -> None:
    """The scheduler's own alphabet, an empty value and 40 characters all pass."""
    result = _make_dry_run(f"MOLECULE_INSTANCE_SUFFIX={suffix}", target=target)

    assert result.returncode == 0, (
        f"{target} refused the supported identity {suffix!r}: {result.stderr!r}"
    )


@pytest.mark.parametrize("suffix", _UNSAFE_SUFFIXES)
def test_unsafe_command_line_run_identity_is_refused_at_parse_time(
    suffix: str,
) -> None:
    """A shell or make payload on the command line is refused before any recipe."""
    _assert_parse_time_refusal(
        _make_dry_run(f"MOLECULE_INSTANCE_SUFFIX={suffix}"), _SUFFIX_DIAGNOSTIC
    )


@pytest.mark.parametrize("suffix", _UNSAFE_SUFFIXES)
def test_unsafe_environment_run_identity_is_refused_at_parse_time(
    suffix: str,
) -> None:
    """An exported payload is refused on the same terms as a command-line one."""
    _assert_parse_time_refusal(
        _make_dry_run(env={"MOLECULE_INSTANCE_SUFFIX": suffix}), _SUFFIX_DIAGNOSTIC
    )


@given(suffix=_GENERATED_SUFFIXES)
@settings(max_examples=15, deadline=None)
def test_generated_run_identities_are_accepted_exactly_when_safe(suffix: str) -> None:
    """The parse-time rule holds for every value, not only the pinned tables."""
    result = _make_dry_run(env={"MOLECULE_INSTANCE_SUFFIX": suffix})
    is_safe = set(suffix) <= _SUFFIX_ALPHABET and suffix not in _RESERVED_SUFFIXES

    if is_safe:
        assert result.returncode == 0, (
            f"make refused the safe identity {suffix!r}: {result.stderr!r}"
        )
        return

    _assert_parse_time_refusal(result, _ANY_SUFFIX_DIAGNOSTIC)


@pytest.mark.parametrize("invoke", _SUFFIX_INPUT_ROUTES)
@pytest.mark.parametrize("suffix", _ESCAPING_SUFFIXES)
def test_relative_directory_run_identity_is_refused_at_parse_time(
    invoke: cabc.Callable[[str], subprocess.CompletedProcess[str]], suffix: str
) -> None:
    """A bare '.' or '..' names no log directory of its own, so make refuses it."""
    _assert_parse_time_refusal(invoke(suffix), _ESCAPE_DIAGNOSTIC)


def test_makeflags_inherited_run_identity_is_refused_at_parse_time() -> None:
    """A suffix inherited through ``MAKEFLAGS`` is treated as a command-line one."""
    result = _make_dry_run(
        env={"MAKEFLAGS": '-- MOLECULE_INSTANCE_SUFFIX=a";b'},
        # A private scenario target has no scheduler guard of its own, so the
        # refusal can only come from the run-identity check.
        target="molecule-scenario-shellcheck-rocky10",
    )

    _assert_parse_time_refusal(result, _SUFFIX_DIAGNOSTIC)


def test_make_syntax_in_a_run_identity_never_executes(tmp_path: Path) -> None:
    """The guard must not expand the value it is validating.

    A command-line variable is recursive, so make expands it wherever it
    exports it -- including every ``$(shell ...)`` call made while parsing.
    This payload would therefore run during parsing unless the Makefile stored
    the text without expanding it. The marker proves nothing ran.
    """
    marker = tmp_path / "executed"
    result = _make_dry_run(f"MOLECULE_INSTANCE_SUFFIX=$(shell touch {marker})")

    _assert_parse_time_refusal(result, _SUFFIX_DIAGNOSTIC)
    assert not marker.exists(), (
        "make expanded the run identity while parsing, so the payload ran "
        f"before the guard could refuse it: {marker}"
    )


def test_cleaned_environment_carries_no_molecule_settings() -> None:
    """The scrubbed environment hides host MOLECULE_* and make flag variables."""
    names = set(_clean_environment())
    leaked = {n for n in names if n.startswith("MOLECULE_")} | (
        names & _SCRUBBED_VARIABLES
    )
    assert not leaked, f"host settings leaked into the test environment: {leaked}"
