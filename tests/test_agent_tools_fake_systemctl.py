"""Contract tests for the fake systemd manager used by role tests.

Run with::

    uv run pytest tests/test_agent_tools_fake_systemctl.py
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest
from agent_tools_fake_systemctl import (
    FAKE_SYSTEMCTL_LOG_ENV,
    FAKE_SYSTEMCTL_STATE_ENV,
    FAKE_SYSTEMCTL_STATE_FILE,
    FakeSystemctlState,
)
from agent_tools_fake_systemctl import (
    write_fake_systemctl as legacy_write_fake_systemctl,
)
from agent_tools_fake_systemctl_factory import write_fake_systemctl


@pytest.mark.parametrize(
    "unit",
    ["codegraph-engine.service", "codegraph-engine-liveness.timer"],
    ids=["engine", "liveness-timer"],
)
def test_default_scope_show_reports_a_loaded_unit(
    tmp_path: pathlib.Path, unit: str
) -> None:
    """Answer the bare ``show`` Ansible issues before it acts on a unit.

    The hand-off path stops units that exist on the host, but CI has none, so
    the fake must report a loaded unit for that path to stay testable on a
    provisioned machine.
    """
    fake_bin = tmp_path / "fake-bin"
    log_path = tmp_path / "systemctl.jsonl"
    write_fake_systemctl(fake_bin, log_path)
    environment = {
        **os.environ,
        FAKE_SYSTEMCTL_LOG_ENV: str(log_path),
        FAKE_SYSTEMCTL_STATE_ENV: str(fake_bin / FAKE_SYSTEMCTL_STATE_FILE),
    }

    result = subprocess.run(
        [sys.executable, str(fake_bin / "systemctl"), "show", unit],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "LoadState=loaded" in result.stdout, (
        f"a bare show for {unit} must report a loaded unit; got {result.stdout!r}"
    )


def test_the_installed_fake_runs_the_test_interpreter(
    tmp_path: pathlib.Path,
) -> None:
    """The installed copy runs on the interpreter that runs pytest."""
    fake_bin = tmp_path / "fake-bin"
    write_fake_systemctl(fake_bin, tmp_path / "systemctl.jsonl")

    first_line = (fake_bin / "systemctl").read_text(encoding="utf-8").splitlines()[0]

    assert first_line == f"#!{sys.executable}", first_line


def test_the_legacy_writer_interface_is_preserved(tmp_path: pathlib.Path) -> None:
    """The legacy import and positional state argument still work."""
    fake_bin = tmp_path / "fake-bin"
    legacy_write_fake_systemctl(
        fake_bin,
        tmp_path / "calls.jsonl",
        FakeSystemctlState(runtime_state="inactive"),
    )

    assert (fake_bin / "systemctl").is_file(), "the legacy call must install the fake"
    environment = {
        **os.environ,
        FAKE_SYSTEMCTL_LOG_ENV: str(tmp_path / "calls.jsonl"),
        FAKE_SYSTEMCTL_STATE_ENV: str(fake_bin / FAKE_SYSTEMCTL_STATE_FILE),
    }
    active = subprocess.run(
        [
            sys.executable,
            str(fake_bin / "systemctl"),
            "is-active",
            "codegraph-engine.service",
        ],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert active.returncode == 3, active.stderr
    assert active.stdout.strip() == "inactive", (
        "the positional state must reach the installed fake"
    )

    with pytest.raises(ValueError, match="either"):
        legacy_write_fake_systemctl(
            fake_bin,
            tmp_path / "calls2.jsonl",
            FakeSystemctlState(),
            options=FakeSystemctlState(),
        )
