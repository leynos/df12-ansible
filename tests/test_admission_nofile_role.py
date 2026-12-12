"""Exercise admission descriptor configuration through real Ansible tasks.

Activation belongs to the systemd Molecule scenario. These local contracts
replace only the uv installer, and render units in a disposable home.
"""

from __future__ import annotations

import typing as typ

import pytest
from admission_package_install import write_uv_stub
from admission_systemctl_stub import write_delegating_systemctl
from conftest import REPO_ROOT
from role_harness import FailedRoleResult, RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def harness(tmp_path: Path) -> RoleHarness:
    """Run the admission role against an isolated home and manager state."""
    import os

    bin_dir = write_delegating_systemctl(tmp_path)
    return RoleHarness(
        tmp_path / "runner",
        "df12.buildlimits.admission",
        config=RoleHarnessConfig(
            collections_path=REPO_ROOT / "ansible/ansible_collections",
            extra_envvars={
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            },
        ),
    )


def _variables(home: Path) -> dict[str, object]:
    """Configure units without installing tools or activating host services."""
    return {
        "admission_home": str(home),
        "admission_uv": str(write_uv_stub(home)),
        "admission_activate": False,
        "ansible_env": {"HOME": str(home), "PATH": "/usr/bin:/bin"},
    }


@pytest.mark.parametrize(
    "limit", [None, 4096, 131072], ids=["default", "minimum", "override"]
)
def test_supervisor_unit_sets_both_descriptor_limits(
    harness: RoleHarness, tmp_path: Path, limit: int | None
) -> None:
    """The rendered unit gives the supervisor explicit soft and hard headroom."""
    home = tmp_path / "home"
    variables = _variables(home)
    if limit is not None:
        variables["admission_nofile_limit"] = limit
    result = harness.converge(variables)
    assert result.is_successful(), result
    unit = home / ".config/systemd/user/buildlimits-supervisor.service"
    expected = limit if limit is not None else 524288
    assert f"LimitNOFILE={expected}:{expected}\n" in unit.read_text(), (
        "the supervisor must receive both configured descriptor limits"
    )
    # The server has a separate process model and keeps its own inherited limits.
    server = home / ".config/systemd/user/buildlimits-sccache.service"
    assert "LimitNOFILE=" not in server.read_text(), (
        "sccache sizing requires independent evidence"
    )


@pytest.mark.parametrize(
    "limit", [0, -1, 1024, 4095, True, 65536.5, "infinity", "banana"]
)
def test_invalid_descriptor_limit_fails_before_installation(
    harness: RoleHarness, tmp_path: Path, limit: object
) -> None:
    """Unsupported limits fail before the role writes a package or a unit."""
    home = tmp_path / "home"
    variables = _variables(home)
    variables["admission_nofile_limit"] = limit
    result = harness.converge(variables)
    assert isinstance(result, FailedRoleResult), result
    assert not (home / ".config").exists(), "validation must precede configuration"
    assert not (home / ".local/bin/uv.log").exists(), (
        "validation must precede every call to uv"
    )


def test_decimal_string_descriptor_limit_reaches_the_unit(
    harness: RoleHarness, tmp_path: Path
) -> None:
    """The site chain's rendered decimal text still configures both limits."""
    home = tmp_path / "home"
    variables = _variables(home)
    variables["admission_nofile_limit"] = "65536"
    result = harness.converge(variables)
    assert result.is_successful(), result
    unit = home / ".config/systemd/user/buildlimits-supervisor.service"
    assert "LimitNOFILE=65536:65536\n" in unit.read_text(), (
        "decimal text must render the requested supervisor limits"
    )


@pytest.mark.parametrize("drain_timeout", [None, 300], ids=["default", "custom"])
def test_notify_start_budget_covers_drain_and_manager_probes(
    harness: RoleHarness, tmp_path: Path, drain_timeout: int | None
) -> None:
    """Render an explicit start budget beyond the drain and bounded queries."""
    home = tmp_path / "home"
    variables = _variables(home)
    if drain_timeout is not None:
        variables["admission_drain_timeout_seconds"] = drain_timeout
    result = harness.converge(variables)
    assert result.is_successful(), result
    unit = home / ".config/systemd/user/buildlimits-supervisor.service"
    value = next(
        (
            line.partition("=")[2]
            for line in unit.read_text().splitlines()
            if line.startswith("TimeoutStartSec=")
        ),
        None,
    )
    assert value is not None, "notify startup must not inherit the manager's timeout"
    configured_drain = drain_timeout if drain_timeout is not None else 120
    assert float(value) > configured_drain + 12.5, (
        "startup must cover drain plus bounded private/public queries and socket probe"
    )
