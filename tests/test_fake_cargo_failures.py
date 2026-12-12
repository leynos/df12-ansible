"""Exercise the fake Cargo CLI's state failures and overlapping writers.

These subprocess tests use the same executable as the Rocky 10 scenario.
They protect diagnostics and persisted state independently of Ansible.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from rust_crates_scenario import FAKE_CARGO, SCENARIO_DIR


@pytest.mark.parametrize(
    "state",
    [None, "{", "[]", "{}", '{"installed_lines": 1}', '{"installed_lines": [1]}'],
)
def test_invalid_state_has_cli_diagnostic(tmp_path: Path, state: str | None) -> None:
    """Missing, malformed, and invalid-schema state fails without a traceback."""
    state_path = tmp_path / "state.json"
    if state is not None:
        state_path.write_text(state, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(FAKE_CARGO), "install", "--list"],
        env=os.environ | {"CARGO_FAKE_STATE": str(state_path)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode != 0, "invalid state must fail"
    assert "fake Cargo state error:" in result.stderr, (
        "the CLI must explain the state failure"
    )
    assert "Traceback" not in result.stderr, (
        "expected input failures must not leak tracebacks"
    )


def test_unreadable_state_has_cli_diagnostic(tmp_path: Path) -> None:
    """A directory used as state deterministically exercises an I/O failure."""
    result = subprocess.run(
        [sys.executable, str(FAKE_CARGO), "install", "--list"],
        env=os.environ | {"CARGO_FAKE_STATE": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode != 0, "unreadable state must fail"
    assert "fake Cargo state error:" in result.stderr, (
        "I/O failures need a CLI diagnostic"
    )
    assert "Traceback" not in result.stderr, "I/O failures must not leak tracebacks"


_WEAVE_INSTALL_PREFIX = [
    "install",
    "--git",
    "https://github.com/Ataraxy-Labs/weave.git",
    "--tag",
    "v0.7.1",
    "--locked",
    "--force",
]


def _install_argv(root: Path, crate: str) -> list[str]:
    """Return the role's install argv for *crate* under *root*."""
    return [*_WEAVE_INSTALL_PREFIX, "--root", str(root), crate]


def test_listing_creates_no_lock_state_or_log(tmp_path: Path) -> None:
    """The query command inspects state without creating fixture files."""
    state_path = tmp_path / "state.json"
    log_path = tmp_path / "commands.jsonl"
    lock_path = tmp_path / "state.json.lock"
    state_path.write_text(
        json.dumps({"installed_lines": ["weave-cli v0.3.6 (src):"]}), encoding="utf-8"
    )
    before = state_path.read_bytes()
    env = os.environ | {
        "CARGO_FAKE_STATE": str(state_path),
        "CARGO_FAKE_LOG": str(log_path),
    }

    result = subprocess.run(
        [sys.executable, str(FAKE_CARGO), "install", "--list"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )

    assert result.stdout.splitlines() == ["weave-cli v0.3.6 (src):"], (
        "the query must print the recorded listing"
    )
    assert state_path.read_bytes() == before, "a query must not rewrite state"
    assert not lock_path.exists(), "a query must not create the sidecar lock"
    assert not log_path.exists(), "a query must not create the command log"


@pytest.mark.parametrize(
    "tag",
    [
        pytest.param("v0.3.6", id="superseded-tag"),
        pytest.param("v9.9.9", id="unreleased-tag"),
        pytest.param("not-a-tag", id="not-a-tag"),
    ],
)
def test_install_rejects_a_tag_the_role_does_not_pin(tag: str, tmp_path: Path) -> None:
    """Only the pinned tag installs; any other invocation is unsupported.

    The fixture exists to notice when the role's pinned Weave tag drifts. If
    it accepted any tag it would record a pinned install for a command the
    role never issues, and the drift would pass unremarked.
    """
    state_path = tmp_path / "state.json"
    log_path = tmp_path / "commands.jsonl"
    state_path.write_text(json.dumps({"installed_lines": []}), encoding="utf-8")
    before = state_path.read_bytes()
    env = os.environ | {
        "CARGO_FAKE_STATE": str(state_path),
        "CARGO_FAKE_LOG": str(log_path),
        "CARGO_FAKE_WEAVE": str(SCENARIO_DIR / "files/fake-weave.py"),
    }
    argv = [
        "install",
        "--git",
        "https://github.com/Ataraxy-Labs/weave.git",
        "--tag",
        tag,
        "--locked",
        "--force",
        "--root",
        str(tmp_path / "cargo"),
        "weave-cli",
    ]

    result = subprocess.run(
        [sys.executable, str(FAKE_CARGO), *argv],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode != 0, f"tag {tag!r} must not install"
    assert "unsupported fake Cargo invocation" in result.stderr, (
        "an unpinned tag must be reported as an unsupported invocation"
    )
    assert state_path.read_bytes() == before, (
        "a rejected install must not rewrite the recorded listing"
    )
    assert not log_path.exists(), "a rejected install must not be logged"


def test_install_creates_and_uses_the_sidecar_lock(tmp_path: Path) -> None:
    """An install creates the sidecar lock the query declines to create."""
    state_path = tmp_path / "state.json"
    log_path = tmp_path / "commands.jsonl"
    lock_path = tmp_path / "state.json.lock"
    state_path.write_text(json.dumps({"installed_lines": []}), encoding="utf-8")
    env = os.environ | {
        "CARGO_FAKE_STATE": str(state_path),
        "CARGO_FAKE_LOG": str(log_path),
        "CARGO_FAKE_WEAVE": str(SCENARIO_DIR / "files/fake-weave.py"),
    }

    subprocess.run(
        [
            sys.executable,
            str(FAKE_CARGO),
            *_install_argv(tmp_path / "cargo", "weave-cli"),
        ],
        env=env,
        capture_output=True,
        timeout=30,
        check=True,
    )

    assert lock_path.exists(), "an install must create the exclusive sidecar lock"
    assert log_path.exists(), "an install must record its invocation"
    lines = json.loads(state_path.read_text(encoding="utf-8"))["installed_lines"]
    assert any(line.startswith("weave-cli ") for line in lines), (
        "an install must update the recorded listing"
    )

    before = state_path.read_bytes()
    subprocess.run(
        [sys.executable, str(FAKE_CARGO), "install", "--list"],
        env=env,
        capture_output=True,
        timeout=30,
        check=True,
    )
    assert state_path.read_bytes() == before, (
        "a query beside an existing lock must still leave state untouched"
    )


def test_concurrent_installs_preserve_state_and_log(tmp_path: Path) -> None:
    """Overlapping CLI installs preserve both crates and every complete log entry."""
    state_path = tmp_path / "state.json"
    log_path = tmp_path / "commands.jsonl"
    state_path.write_text(
        json.dumps({"installed_lines": ["other v1.0.0:"]}), encoding="utf-8"
    )
    root = tmp_path / "cargo"
    env = os.environ | {
        "CARGO_FAKE_STATE": str(state_path),
        "CARGO_FAKE_LOG": str(log_path),
        "CARGO_FAKE_WEAVE": str(SCENARIO_DIR / "files/fake-weave.py"),
    }
    commands = [
        [sys.executable, str(FAKE_CARGO), *_install_argv(root, crate)]
        for crate in ["weave-cli", "weave-driver"] * 16
    ]
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = [
            executor.submit(
                subprocess.run,
                command,
                env=env,
                check=True,
                timeout=30,
                capture_output=True,
            )
            for command in commands
        ]
        for future in futures:
            future.result()
    lines = json.loads(state_path.read_text(encoding="utf-8"))["installed_lines"]
    assert len(lines) == 3, (
        "concurrent updates must retain both crates and the unrelated install"
    )
    assert "other v1.0.0:" in lines, "unrelated installs must survive"
    entries = [
        json.loads(line)["argv"]
        for line in log_path.read_text(encoding="utf-8").splitlines()
    ]
    assert sorted(entries) == sorted(command[2:] for command in commands), (
        "every invocation must remain a complete log record"
    )
