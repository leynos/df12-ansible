"""Fixture-owned paths for the CodeGraph engine role tests.

The engine entry point observes and retires system units and removes a
sudoers policy. A test that ran the real task files on a provisioned
controller would read and change host state. This module owns the temporary
paths, seeds the files a test needs, and exposes the rewritten role overlay
and the fake manager's persisted state. The rewrite itself lives in
``agent_tools_codegraph_engine_overlay``.

The overlay is a test isolation device, not an operating-system sandbox: it
does not confine the Ansible process itself. The Molecule scenario remains the
proof of the real root-owned paths.
"""

from __future__ import annotations

import dataclasses
import typing as typ
from pathlib import Path

from agent_tools_codegraph_engine_overlay import build_engine_overlay
from agent_tools_codegraph_engine_pins import (
    ENGINE_UNIT_NAME,
    LIVENESS_TIMER_NAME,
    EngineFixtureError,
)
from agent_tools_fake_systemctl_common import FakeEngineModel
from agent_tools_fake_systemctl_factory import (
    read_systemctl_state,
    read_systemctl_violations,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
ENGINE_ROLE_SOURCE = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
)
VIOLATIONS_FILE = "systemctl-violations.jsonl"
ENGINE_UNIT_BODY = b"# fixture-owned engine unit\n[Service]\nExecStart=/bin/true\n"
LIVENESS_TIMER_BODY = b"# fixture-owned liveness timer\n[Timer]\nOnBootSec=5min\n"
SUDOERS_BODY = b"fixture ALL=(root) NOPASSWD: NONE\n"
MEMINFO_BODY = b"MemTotal:       67108864 kB\n"
CGROUP_MEMORY_BODY = b"max\n"
GETCONF_BODY = b"#!/bin/sh\nprintf '4096\\n'\n"


@dataclasses.dataclass(frozen=True, slots=True)
class CodegraphEngineFixture:
    """Paths a fixture-owned CodeGraph engine role run may observe or change.

    Parameters
    ----------
    root : Path
        Fixture root; every other path is below it.
    roles_path : Path
        Temporary roles search path holding only the rewritten overlay role.
    engine_unit : Path
        Fixture-owned ``codegraph-engine.service`` unit file.
    liveness_timer : Path
        Fixture-owned ``codegraph-engine-liveness.timer`` unit file.
    telemetry_timer : Path
        Telemetry sampler timer path; the fixture never creates it, so the hand-off
        only observes that it is absent.
    sudoers : Path
        Fixture-owned ``sysdoctor-codegraph`` sudoers policy file.
    meminfo : Path
        Fixture-owned ``/proc/meminfo`` contents.
    cgroup_memory : Path
        Fixture-owned root cgroup ``memory.max`` contents.
    getconf : Path
        Fixture-owned ``getconf`` executable reporting the page size.
    """

    root: Path
    roles_path: Path
    engine_unit: Path
    liveness_timer: Path
    telemetry_timer: Path
    sudoers: Path
    meminfo: Path
    cgroup_memory: Path
    getconf: Path

    @property
    def role_directory(self) -> Path:
        """Rewritten ``agent_tools`` role below the roles search path.

        Returns
        -------
        Path
            Directory Ansible resolves as the ``agent_tools`` role.
        """
        return self.roles_path / "agent_tools"

    @property
    def unit_files(self) -> dict[str, Path]:
        """Unit files keyed by systemd unit name.

        Returns
        -------
        dict[str, Path]
            The engine service and liveness timer unit paths.
        """
        return {
            ENGINE_UNIT_NAME: self.engine_unit,
            LIVENESS_TIMER_NAME: self.liveness_timer,
        }

    @property
    def unit_bytes(self) -> dict[str, bytes]:
        """Contents of each present fixture unit file.

        Returns
        -------
        dict[str, bytes]
            Unit name to file contents; absent units are omitted.
        """
        return {
            name: path.read_bytes()
            for name, path in self.unit_files.items()
            if path.exists()
        }


def build_engine_fixture(
    tmp_path: Path,
    *,
    role_source: Path = ENGINE_ROLE_SOURCE,
) -> CodegraphEngineFixture:
    """Build the reviewed role overlay and fixture paths under *tmp_path*.

    Parameters
    ----------
    tmp_path : Path
        Per-test temporary directory that owns every fixture path.
    role_source : Path, default=ENGINE_ROLE_SOURCE
        Role directory to copy. Tests substitute a mutated copy to prove the
        drift guard rejects it.

    Returns
    -------
    CodegraphEngineFixture
        Fixture with a complete ``agent_tools`` overlay in ``role_directory``.
    """
    root = (tmp_path / "codegraph-engine-fixture").resolve()
    _require_within(tmp_path.resolve(), root)
    fixture = CodegraphEngineFixture(
        root=root,
        roles_path=root / "roles",
        engine_unit=root / f"etc/systemd/system/{ENGINE_UNIT_NAME}",
        liveness_timer=root / f"etc/systemd/system/{LIVENESS_TIMER_NAME}",
        telemetry_timer=root / "etc/systemd/system/codegraph-telemetry-sampler.timer",
        sudoers=root / "etc/sudoers.d/sysdoctor-codegraph",
        meminfo=root / "proc/meminfo",
        cgroup_memory=root / "sys/fs/cgroup/memory.max",
        getconf=root / "bin/getconf",
    )
    _assert_fixture_paths(fixture)
    _seed_host_reads(fixture)
    build_engine_overlay(
        role_source,
        fixture.role_directory,
        redirects={
            "engine_unit": str(fixture.engine_unit),
            "liveness_timer": str(fixture.liveness_timer),
            "telemetry_timer": str(fixture.telemetry_timer),
            "sudoers": str(fixture.sudoers),
            "meminfo": str(fixture.meminfo),
            "cgroup_memory": str(fixture.cgroup_memory),
            "getconf": str(fixture.getconf),
        },
    )
    return fixture


def _seed_host_reads(fixture: CodegraphEngineFixture) -> None:
    """Create the reviewed host-read fixtures and make getconf executable."""
    _write_fixture_file(fixture, fixture.meminfo, MEMINFO_BODY)
    _write_fixture_file(fixture, fixture.cgroup_memory, CGROUP_MEMORY_BODY)
    _write_fixture_file(fixture, fixture.getconf, GETCONF_BODY)
    fixture.getconf.chmod(0o755)


def seed_present_units(fixture: CodegraphEngineFixture) -> None:
    """Create both fixture unit files with stable marker content.

    Parameters
    ----------
    fixture : CodegraphEngineFixture
        Fixture whose unit paths receive the seeded files.
    """
    _write_fixture_file(fixture, fixture.engine_unit, ENGINE_UNIT_BODY)
    _write_fixture_file(fixture, fixture.liveness_timer, LIVENESS_TIMER_BODY)


def seed_sudoers(fixture: CodegraphEngineFixture) -> None:
    """Create the fixture sudoers policy so hand-off removal is observable.

    Parameters
    ----------
    fixture : CodegraphEngineFixture
        Fixture whose sudoers path receives the seeded file.
    """
    _write_fixture_file(fixture, fixture.sudoers, SUDOERS_BODY)


def engine_model_for(
    fixture: CodegraphEngineFixture,
    tmp_path: Path,
    initial_states: dict[str, dict[str, object]] | None = None,
) -> FakeEngineModel:
    """Build the strict fake manager model for one fixture-owned run.

    Parameters
    ----------
    fixture : CodegraphEngineFixture
        Fixture supplying the unit files whose presence decides state.
    tmp_path : Path
        The role run's temporary directory, which receives violations.
    initial_states : dict[str, dict[str, object]] | None, default=None
        Per-unit initial runtime and enablement values for the model.

    Returns
    -------
    FakeEngineModel
        Strict model wired to the fixture units and the run's log.
    """
    return FakeEngineModel(
        unit_files={name: str(path) for name, path in fixture.unit_files.items()},
        violations_log=str(tmp_path / VIOLATIONS_FILE),
        initial_states=initial_states,
    )


def read_engine_state(
    tmp_path: Path,
) -> dict[str, dict[str, object]]:
    """Return the fake manager's persisted state for the fixture units.

    Parameters
    ----------
    tmp_path : Path
        The role run's temporary directory.

    Returns
    -------
    dict[str, dict[str, object]]
        Unit name to the persisted ``runtime`` and ``enabled`` values.
    """
    state = read_systemctl_state(tmp_path / "fake-bin")
    return typ.cast("dict[str, dict[str, object]]", state.get("engine_units") or {})


def read_engine_violations(tmp_path: Path) -> list[dict[str, object]]:
    """Return the strict fake manager's refused calls for one role run.

    Parameters
    ----------
    tmp_path : Path
        The role run's temporary directory.

    Returns
    -------
    list[dict[str, object]]
        One ``argv`` and ``reason`` mapping per refused call.
    """
    return read_systemctl_violations(tmp_path / VIOLATIONS_FILE)


def _require_within(root: Path, candidate: Path) -> None:
    """Refuse *candidate* when it resolves outside *root*.

    Raises
    ------
    EngineFixtureError
        If the resolved candidate is not below the resolved root.
    """
    if not candidate.resolve().is_relative_to(root.resolve()):
        message = f"{candidate} resolves outside the fixture root {root}"
        raise EngineFixtureError(message)


def _assert_fixture_paths(fixture: CodegraphEngineFixture) -> None:
    """Refuse any fixture path that escapes its root, including by a link."""
    for path in (
        fixture.roles_path,
        fixture.role_directory,
        fixture.engine_unit,
        fixture.liveness_timer,
        fixture.telemetry_timer,
        fixture.sudoers,
        fixture.meminfo,
        fixture.cgroup_memory,
        fixture.getconf,
    ):
        _require_within(fixture.root, path)


def _write_fixture_file(
    fixture: CodegraphEngineFixture,
    path: Path,
    body: bytes,
) -> None:
    """Write one fixture file after re-checking its containment."""
    _assert_fixture_paths(fixture)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
