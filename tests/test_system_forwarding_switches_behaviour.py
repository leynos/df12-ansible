"""Switch the rootless kind and forwarding features off, and read faults.

Uses the disposable role of ``system_container_host_fixtures``: nothing
here loads a module, changes a sysctl or touches nftables.
"""

from __future__ import annotations

import os
import re
import typing as typ

import pytest
import yaml
from system_container_host_fixtures import MODULES, ROLE_DIR

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from system_container_host_fixtures import Host


def test_the_modules_are_checked_before_the_role_writes_anything() -> None:
    """The preflight is the first thing the real entry point does."""
    tasks = yaml.safe_load((ROLE_DIR / "tasks/main.yml").read_text(encoding="utf-8"))

    first = tasks[0]

    included = first["ansible.builtin.include_tasks"]
    assert included == "rootless_kind_preflight.yml", first
    assert first["when"] == "system_rootless_kind_prerequisites | bool", first


def test_switching_the_kind_modules_off_removes_only_the_list(
    tmp_path: Path,
    make_container_host: cabc.Callable[..., Host],
) -> None:
    """The load list goes; loaded modules stay until the next boot."""
    host = make_container_host()
    host.harness.converge(host.variables(system_rootless_kind_prerequisites=True))
    loaded = host.loaded

    result = host.harness.converge(host.variables())

    assert result.is_successful(), result
    assert not (tmp_path / "modules-load.conf").exists(), "the list must go"
    assert host.loaded == loaded, "nothing may be loaded or unloaded"
    kept = [name for name in loaded if (tmp_path / "sys-module" / name).exists()]
    assert kept == loaded, "loaded modules must stay"


def test_a_shared_kernel_gets_the_list_and_no_load(
    tmp_path: Path,
    make_container_host: cabc.Callable[..., Host],
) -> None:
    """With apply off, the modules are listed for boot and not loaded."""
    host = make_container_host()

    result = host.harness.converge(
        host.variables(
            system_rootless_kind_prerequisites=True,
            system_rootless_kind_apply=False,
        )
    )

    assert result.is_successful(), result
    listed = (tmp_path / "modules-load.conf").read_text().splitlines()[1:]
    assert listed == list(MODULES), listed
    assert host.loaded == [], "no module may be loaded"


def test_switching_forwarding_off_without_apply_keeps_the_guard(
    tmp_path: Path,
    make_container_host: cabc.Callable[..., Host],
) -> None:
    """Forwarding may still be on, so its guard must not be taken away."""
    host = make_container_host("system_ipv4_forwarding_left_in_place")
    host.harness.converge(host.variables(system_ipv4_forwarding=True))

    result = host.harness.converge(host.variables())

    assert result.is_successful(), result
    for name in ("libexec/guard.py", "guard.nft", "units/df12-forward-guard.service"):
        assert (tmp_path / name).exists(), f"{name} must stay"
    report = str(host.harness.read_outcomes())
    assert "system_ipv4_forwarding_apply" in report, "the run must say what is needed"


def test_declining_the_guard_without_apply_keeps_its_rules(
    tmp_path: Path,
    make_container_host: cabc.Callable[..., Host],
) -> None:
    """The table may be loaded, so the file that names it must survive."""
    host = make_container_host()
    host.harness.converge(host.variables(system_ipv4_forwarding=True))

    result = host.harness.converge(
        host.variables(system_ipv4_forwarding=True, system_ipv4_forwarding_guard=False)
    )

    assert result.is_successful(), result
    assert (tmp_path / "guard.nft").exists(), "a later run needs the rules"


@pytest.mark.parametrize(
    ("command", "succeeds"),
    [(["false"], True), (["ls", "/nonexistent-redirect-settings"], False)],
    ids=["no match", "fault"],
)
def test_a_redirect_read_that_faults_fails_the_run(
    command: list[str],
    make_container_host: cabc.Callable[..., Host],
    *,
    succeeds: bool,
) -> None:
    """Status 1 means nothing matched; 2 means the read itself failed."""
    host = make_container_host()

    result = host.harness.converge(
        host.variables(
            system_ipv4_forwarding=True,
            system_ipv4_forwarding_redirect_command=command,
        )
    )

    assert result.is_successful() is succeeds, result


def test_missing_and_dangling_sysctl_sources_are_not_faults(
    tmp_path: Path,
    make_container_host: cabc.Callable[..., Host],
) -> None:
    """Hosts lack some of these places, and may hold a link to nothing."""
    host = make_container_host()
    (tmp_path / "sysctl.d/99-sysctl.conf").symlink_to(tmp_path / "gone.conf")

    result = host.harness.converge(
        host.variables(
            system_ipv4_forwarding=True,
            system_ipv4_forwarding_sysctl_sources=[
                str(tmp_path / "sysctl.d"),
                str(tmp_path / "absent.d"),
                str(tmp_path / "absent.conf"),
            ],
        )
    )

    assert result.is_successful(), result


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_a_sysctl_file_that_cannot_be_read_fails_the_run(
    tmp_path: Path,
    make_container_host: cabc.Callable[..., Host],
) -> None:
    """Discovery does not report a clean host when it could not look."""
    host = make_container_host()
    (tmp_path / "sysctl.d/10-foreign.conf").chmod(0)

    result = host.harness.converge(host.variables(system_ipv4_forwarding=True))

    assert not result.is_successful(), result


def test_the_role_never_sets_ipv6_forwarding() -> None:
    """No file the role runs or installs names an IPv6 forwarding setting."""
    setting = re.compile(r"ipv6[./]conf|ipv6[./_]\S*forwarding|net[./]ipv6")
    parts = ("tasks", "templates", "files", "handlers", "vars", "defaults")
    files = [
        path
        for part in parts
        for path in (ROLE_DIR / part).rglob("*")
        if path.is_file()
    ]

    found = [
        f"{path.name}: {line.strip()}"
        for path in files
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines()
        if setting.search(line)
    ]

    assert files, "the role has files to read"
    assert found == [], found


def test_the_declined_guard_is_removed_in_its_own_tasks_and_in_order() -> None:
    """Stop the watcher, take the table away, and only then drop its rules."""
    guard = yaml.safe_load(
        (ROLE_DIR / "tasks/ipv4_forwarding_guard.yml").read_text(encoding="utf-8")
    )
    declined = yaml.safe_load(
        (ROLE_DIR / "tasks/ipv4_forwarding_guard_declined.yml").read_text(
            encoding="utf-8"
        )
    )

    names = [task["name"] for task in guard]
    include = names.index("Remove a guard the operator has since declined")
    assert names.index("Write the forwarding guard unit") < include, names
    assert include < names.index("Apply forwarding to the running host"), names
    assert guard[include]["ansible.builtin.include_tasks"] == (
        "ipv4_forwarding_guard_declined.yml"
    ), guard[include]
    block = declined[-1]["block"]
    assert [task["name"] for task in block] == [
        "Stop the guard unit that still enforces the declined table",
        "Remove the declined guard table",
        "Remove the declined guard rules",
    ], block
