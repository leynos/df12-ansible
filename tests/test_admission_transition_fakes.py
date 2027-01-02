"""Default-gate contracts for the admission transition command substitutes.

The `systemctl` substitute must fail closed: only the exact argument vectors
the production tasks use may reach a simulated operation, and every other
vector must be recorded as a rejection and exit non-zero. These cases exercise
the substitute directly, without Ansible, so the boundary is pinned cheaply.
"""

from __future__ import annotations

import json
import os
import subprocess
import tomllib
from pathlib import Path

import pytest
from admission_transition_fakes import FakeCommands, install_fakes
from admission_transition_state import EXECUTABLES


@pytest.fixture
def fakes(tmp_path: Path) -> FakeCommands:
    """Install the substitutes under a disposable root."""
    return install_fakes(tmp_path, tmp_path / "supervisor.pid")


def _run(
    executable: Path, arguments: tuple[str, ...]
) -> subprocess.CompletedProcess[str]:
    """Run one substitute with an argument vector, never raising."""
    return subprocess.run(
        [str(executable), *arguments],
        check=False,
        capture_output=True,
        text=True,
    )


JOURNAL_ARGUMENTS = (
    "--user",
    "--unit",
    "buildlimits-supervisor.service",
    "--no-pager",
    "--lines",
    "50",
)


def test_journal_accepts_the_production_query(fakes: FakeCommands) -> None:
    """The production journal query returns the fixture output."""
    result = _run(fakes.root / "fakes/bin/journalctl", JOURNAL_ARGUMENTS)

    assert result.returncode == 0, result.stderr
    events = fakes.events("journal")
    assert events and not events[-1].get("rejected"), (
        "the production query must not be rejected"
    )


def test_journal_rejects_a_wrong_unit(fakes: FakeCommands) -> None:
    """A journal query for another unit is rejected."""
    arguments = (*JOURNAL_ARGUMENTS[:2], "other.service", *JOURNAL_ARGUMENTS[3:])

    result = _run(fakes.root / "fakes/bin/journalctl", arguments)

    assert result.returncode == 2, "a wrong-unit journal query must fail"
    events = fakes.events("journal")
    assert events and events[-1].get("rejected") is True, (
        "the wrong-unit query must be recorded as a rejection"
    )


def _run_uv(
    fakes: FakeCommands, arguments: tuple[str, ...]
) -> subprocess.CompletedProcess[str]:
    """Run the `uv` substitute with one argument vector."""
    environment = os.environ | {
        "UV_TOOL_BIN_DIR": str(fakes.bin_dir),
        "UV_TOOL_DIR": str(fakes.tools),
        "PATH": f"{fakes.bin_dir}:/usr/bin:/bin",
    }
    return subprocess.run(
        [str(fakes.uv), *arguments],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )


INSTALL_ARGUMENTS = (
    "tool",
    "install",
    "--python",
    "3.14",
    "--reinstall",
    "--force",
    "--compile-bytecode",
    "buildlimits @ git+https://github.com/leynos/buildlimits@" + "a" * 40,
)


def test_uv_accepts_the_production_install(fakes: FakeCommands) -> None:
    """The production install vector writes a receipt and the console links."""
    result = _run_uv(fakes, INSTALL_ARGUMENTS)

    assert result.returncode == 0, result.stderr
    receipt_path = fakes.tools / "buildlimits/uv-receipt.toml"
    assert receipt_path.exists(), "the accepted install must write a receipt"
    environment = (fakes.tools / "buildlimits/bin").resolve()
    for executable in EXECUTABLES:
        link = fakes.bin_dir / executable
        assert link.is_symlink(), f"the install must link {executable}"
        target = link.resolve()
        assert target.is_relative_to(environment), (
            f"{executable} must resolve into the installed environment"
        )
        assert target.is_file() and os.access(target, os.X_OK), (
            f"{executable} must be an executable regular file"
        )
    receipt = tomllib.loads(receipt_path.read_text(encoding="utf-8"))
    requirement = receipt["tool"]["requirements"][0]
    assert requirement["git"].endswith("?rev=" + "a" * 40), (
        "the receipt must name the requested revision"
    )
    assert receipt["tool"]["python"] == "3.14", (
        "the receipt must name the requested interpreter"
    )


UNSUPPORTED_INSTALL_ARGUMENTS = (
    *INSTALL_ARGUMENTS[:2],
    "--unexpected-option",
    *INSTALL_ARGUMENTS[2:],
)
WRONG_PYTHON_ARGUMENTS = (*INSTALL_ARGUMENTS[:3], "3.12", *INSTALL_ARGUMENTS[4:])


@pytest.mark.parametrize(
    "arguments",
    [
        UNSUPPORTED_INSTALL_ARGUMENTS,
        WRONG_PYTHON_ARGUMENTS,
        ("tool", "dir", "extra"),
    ],
    ids=["extra-install-option", "wrong-interpreter", "extra-dir-argument"],
)
def test_uv_rejects_unsupported_vectors(
    fakes: FakeCommands, arguments: tuple[str, ...]
) -> None:
    """An unsupported `uv` vector is logged and exits non-zero."""
    result = _run_uv(fakes, arguments)

    assert result.returncode == 2, f"{arguments} must be rejected"
    events = fakes.events("uv")
    assert events and events[-1].get("kind") == "rejected", (
        f"{arguments} must be recorded as a rejection"
    )


def test_status_requires_json(fakes: FakeCommands) -> None:
    """The status helper accepts only the production `--json` invocation."""
    accepted = _run(fakes.status_helper, ("--json",))

    assert accepted.returncode == 0, accepted.stderr
    assert json.loads(accepted.stdout)["healthy"] is True, (
        "the accepted invocation must return a healthy document"
    )

    rejected = _run(fakes.status_helper, ())
    assert rejected.returncode == 2, "a status call without --json must fail"
    events = fakes.events("status")
    assert events and events[-1].get("rejected") is True, (
        "the rejected status call must be logged"
    )


@pytest.mark.parametrize(
    ("arguments", "expected_rc"),
    [
        (("--user", "daemon-reload"), 0),
        (("--user", "is-active", "buildlimits-supervisor.service"), 3),
        (("--user", "is-enabled", "buildlimits-sccache.service", "-l"), 1),
        (("--user", "is-enabled", "buildlimits-outcome-archive.timer"), 1),
        (("--user", "show", "buildlimits-supervisor.service"), 0),
        (
            (
                "--user",
                "show",
                "buildlimits-sccache.service",
                "--property=ActiveState,UnitFileState",
            ),
            0,
        ),
        (
            (
                "--user",
                "show",
                "buildlimits-supervisor.service",
                "--property",
                "ActiveState",
                "--value",
            ),
            0,
        ),
        (("--user", "enable", "buildlimits-sccache.service"), 0),
        (("--user", "disable", "buildlimits-sccache.service"), 0),
        (("--user", "start", "buildlimits-supervisor.service"), 0),
        (("--user", "stop", "buildlimits-sccache.service"), 0),
        (("--user", "restart", "buildlimits-supervisor.service"), 0),
        (
            ("--user", "is-active", "buildlimits-outcome-archive.service"),
            3,
        ),
        (("--user", "stop", "buildlimits-outcome-archive.service"), 0),
        (("--user", "is-system-running", "--wait"), 0),
    ],
    ids=[
        "daemon-reload",
        "is-active",
        "is-enabled",
        "is-enabled-archive-timer",
        "show",
        "show-property-equals",
        "show-property-value",
        "enable",
        "disable",
        "start",
        "stop",
        "restart",
        "is-active-archive-service",
        "stop-archive-service",
        "is-system-running",
    ],
)
def test_supported_vectors_are_accepted(
    fakes: FakeCommands, arguments: tuple[str, ...], expected_rc: int
) -> None:
    """Every supported production vector runs without a rejection."""
    result = _run(fakes.systemctl, arguments)

    assert result.returncode == expected_rc, (
        f"{arguments} exited {result.returncode}: {result.stderr}"
    )
    events = fakes.events("systemctl")
    assert events, f"{arguments} must be logged"
    assert not any(event.get("rejected") for event in events), (
        f"{arguments} must not be recorded as a rejection"
    )


@pytest.mark.parametrize(
    "unit",
    [
        "buildlimits-supervisor.service",
        "buildlimits-sccache.service",
        "buildlimits-outcome-archive.timer",
    ],
    ids=["supervisor", "sccache", "archive-timer"],
)
def test_enablement_round_trips(fakes: FakeCommands, unit: str) -> None:
    """Enabling and disabling each unit is reflected by `is-enabled`."""
    enabled = _run(fakes.systemctl, ("--user", "enable", unit))
    assert enabled.returncode == 0, f"enabling {unit} must succeed"

    query = _run(fakes.systemctl, ("--user", "is-enabled", unit, "-l"))
    assert query.returncode == 0, f"{unit} must report enabled"
    assert query.stdout.strip() == "enabled", f"{unit} must report its stored state"

    disabled = _run(fakes.systemctl, ("--user", "disable", unit))
    assert disabled.returncode == 0, f"disabling {unit} must succeed"

    query = _run(fakes.systemctl, ("--user", "is-enabled", unit, "-l"))
    assert query.returncode == 1, f"{unit} must report disabled"
    assert query.stdout.strip() == "disabled", (
        f"{unit} must report its stored state after disabling"
    )


@pytest.mark.parametrize(
    "arguments",
    [
        (),
        ("--user",),
        ("--user", "stop", "unrelated.service"),
        ("--user", "daemon-reload", "unexpected"),
        ("--user", "restart", "unrelated.service"),
        ("--user", "restart", "buildlimits-sccache.service"),
        ("--user", "enable", "buildlimits-supervisor.service", "extra"),
        ("--user", "show"),
        ("--user", "show", "unrelated.service"),
        ("--user", "is-enabled", "buildlimits-sccache.service", "--quiet"),
        ("--system", "daemon-reload"),
        ("--user", "mask", "buildlimits-supervisor.service"),
        ("--user", "enable", "buildlimits-outcome-archive.service"),
        ("--user", "disable", "buildlimits-outcome-archive.service"),
        ("--user", "is-enabled", "buildlimits-outcome-archive.service"),
        ("--user", "start", "buildlimits-outcome-archive.service"),
        ("--user", "is-system-running"),
    ],
    ids=[
        "empty",
        "scope-only",
        "unrelated-stop",
        "extra-daemon-reload",
        "unrelated-restart",
        "cache-restart",
        "extra-enable",
        "show-without-unit",
        "show-unrelated",
        "is-enabled-extra-option",
        "wrong-scope",
        "unknown-operation",
        "archive-service-enable",
        "archive-service-disable",
        "archive-service-is-enabled",
        "archive-service-start",
        "is-system-running-without-wait",
    ],
)
def test_unsupported_vectors_are_rejected(
    fakes: FakeCommands, arguments: tuple[str, ...]
) -> None:
    """An unsupported vector exits non-zero and is logged as a rejection."""
    result = _run(fakes.systemctl, arguments)

    assert result.returncode == 2, f"{arguments} must be rejected"
    assert not result.stdout, f"{arguments} must not simulate an operation"
    events = fakes.events("systemctl")
    assert events and events[-1].get("rejected") is True, (
        f"{arguments} must be recorded as a rejection"
    )
    assert all(event.get("rejected") is True for event in events), (
        f"{arguments} must not record a normal operation"
    )
