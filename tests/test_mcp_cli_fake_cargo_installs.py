"""Behavioural contracts for the MCP CLI fixture's fake Cargo installs.

The scenario's later probes read what the fake Cargo leaves behind: the
version sidecars the fake Weave executables report, the ``install --list``
provenance and the ``mcp`` shim. These tests run the fixture executables laid
out as prepare lays them out, so a fixture that writes the wrong version fails
here rather than deep inside a Molecule run.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from weave_pin import WEAVE_PIN

SCENARIO = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/mcp_cli/molecule/rocky10"
)
FAKE_CARGO = SCENARIO / "files/fake-cargo.py"
FAKE_WEAVE = SCENARIO / "files/fake-weave.py"
FAKE_CARGO_STATE_NAME = "mcp-cli-fake-cargo-state.json"
FAKE_CARGO_LOG_NAME = "mcp-cli-fake-cargo.log"
WEAVE_GIT_URL = "https://github.com/Ataraxy-Labs/weave.git"
MCP_GIT_URL = "https://github.com/avelino/mcp.git"
WEAVE_CRATES = ("weave-cli", "weave-driver")
# The stale sidecar versions and foreign provenance prepare seeds.
STALE_WEAVE_SIDECARS = {"weave": "0.2.6", "weave-driver": "0.3.6"}
STALE_WEAVE_SOURCE = "https://github.com/example/weave.git?tag=v0.7.1#0000000"
FIXTURE_TIMEOUT_SECONDS = 60


def _prepare_fixture_bin(bin_dir: Path) -> None:
    """Lay out the fake Cargo, fake Weave and stale state as prepare does.

    The fake Cargo writes sidecars beside its own path and the fake Weave reads
    the sidecar named after its own path, so all of them share one directory.
    """
    shutil.copy(FAKE_CARGO, bin_dir / "cargo")
    for binary, stale_version in STALE_WEAVE_SIDECARS.items():
        shutil.copy(FAKE_WEAVE, bin_dir / binary)
        (bin_dir / f"{binary}.version").write_text(
            f"{stale_version}\n", encoding="utf-8"
        )
    (bin_dir / FAKE_CARGO_STATE_NAME).write_text(
        json.dumps({
            "legacy_agent_browser": False,
            "mcp_installed": False,
            "weave_cli_source": STALE_WEAVE_SOURCE,
            "weave_driver_source": STALE_WEAVE_SOURCE,
        }),
        encoding="utf-8",
    )


def _run(
    executable: Path, argv: list[str], *, check: bool = True
) -> subprocess.CompletedProcess[str]:
    """Run a laid-out fixture executable with state kept beside it."""
    environment = {
        **os.environ,
        "MCP_CLI_FAKE_CARGO_STATE": str(executable.parent / FAKE_CARGO_STATE_NAME),
        "MCP_CLI_FAKE_CARGO_LOG": str(executable.parent / FAKE_CARGO_LOG_NAME),
    }
    return subprocess.run(
        [sys.executable, str(executable), *argv],
        check=check,
        capture_output=True,
        text=True,
        env=environment,
        timeout=FIXTURE_TIMEOUT_SECONDS,
    )


def _repair_weave(bin_dir: Path) -> list[str]:
    """Apply the role's forced Weave installs and return the package listing."""
    cargo = bin_dir / "cargo"
    for crate in WEAVE_CRATES:
        _run(
            cargo,
            [
                "install",
                "--git",
                WEAVE_GIT_URL,
                "--tag",
                f"v{WEAVE_PIN}",
                "--locked",
                "--force",
                "--root",
                str(bin_dir),
                crate,
            ],
        )
    return _run(cargo, ["install", "--list"]).stdout.splitlines()


def test_weave_repair_writes_the_pin_to_every_sidecar(tmp_path: Path) -> None:
    """Each repaired executable's sidecar must hold the role's pin."""
    _prepare_fixture_bin(tmp_path)
    _repair_weave(tmp_path)

    sidecars = {
        binary: (tmp_path / f"{binary}.version").read_text(encoding="utf-8").strip()
        for binary in STALE_WEAVE_SIDECARS
    }
    assert sidecars == dict.fromkeys(STALE_WEAVE_SIDECARS, WEAVE_PIN), (
        f"the repaired sidecars must hold the pin {WEAVE_PIN}, not {sidecars}"
    )


def test_weave_repair_lists_both_crates_at_the_pinned_tag(tmp_path: Path) -> None:
    """The package listing must record each crate's pinned version and tag."""
    _prepare_fixture_bin(tmp_path)
    listing = _repair_weave(tmp_path)

    pinned_source = f"{WEAVE_GIT_URL}?tag=v{WEAVE_PIN}#0000000"
    missing = [
        crate
        for crate in WEAVE_CRATES
        if f"{crate} v{WEAVE_PIN} ({pinned_source}):" not in listing
    ]
    assert not missing, f"the package listing must record {missing} at the pin"


def test_weave_repair_answers_the_scenario_probes(tmp_path: Path) -> None:
    """The repaired executables must pass the version and capability probes."""
    _prepare_fixture_bin(tmp_path)
    _repair_weave(tmp_path)

    probes = {
        binary: _run(tmp_path / binary, ["--version"]).stdout.strip()
        for binary in STALE_WEAVE_SIDECARS
    }
    assert probes == {binary: f"{binary} {WEAVE_PIN}" for binary in probes}, (
        f"the repaired executables must report the pin, not {probes}"
    )
    capability = _run(tmp_path / "weave", ["check", "--help"], check=False)
    assert capability.returncode == 0, (
        "the repaired weave executable must answer the check subcommand probe"
    )


def test_stale_weave_fails_the_capability_probe(tmp_path: Path) -> None:
    """Before repair, the seeded stale weave must fail the capability probe."""
    _prepare_fixture_bin(tmp_path)

    capability = _run(tmp_path / "weave", ["check", "--help"], check=False)
    assert capability.returncode == 2, (
        "the stale fixture must not pass the probe the repair exists to satisfy"
    )


def test_mcp_install_leaves_a_runnable_listed_shim(tmp_path: Path) -> None:
    """The mcp install must leave a runnable shim and a listed package."""
    _prepare_fixture_bin(tmp_path)
    cargo = tmp_path / "cargo"
    _run(
        cargo,
        ["install", "--git", MCP_GIT_URL, "--tag", "v0.6.2", "--locked", "mcp"],
    )
    listing = _run(cargo, ["install", "--list"]).stdout.splitlines()

    shim = subprocess.run(
        [str(tmp_path / "mcp")],
        check=True,
        capture_output=True,
        text=True,
        timeout=FIXTURE_TIMEOUT_SECONDS,
    )
    assert shim.stdout == "mcp fixture\n", "the mcp shim must be executable"
    assert any(line.startswith("mcp v0.6.2 (") for line in listing), (
        "the package listing must record the installed mcp CLI"
    )
