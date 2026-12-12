"""Concurrent execution tests for the coderabbit_cli Ansible role.

These tests exercise the credential-permission guarantee when more than one
process can touch the managed home directory. They complement the single-run
behaviour tests by proving that concurrent role runs each leave ``auth.json``
at mode ``0600``, and that a permission monitor never observes a group- or
world-readable credential while the role is creating it.
"""

from __future__ import annotations

import collections.abc as cabc
import stat
import subprocess
import sys
import time
from pathlib import Path

from coderabbit_cli_role_test_utils import (
    RoleRunConfig,
    ansible_playbook_argv,
    prepare_role_run,
    run_ansible_playbook,
    run_role,
)

_PERMISSION_MONITOR = """
import os
import stat
import sys
import time

auth_file, marker, stop_file = sys.argv[1:4]


def observe() -> int | None:
    try:
        return stat.S_IMODE(os.stat(auth_file).st_mode)
    except FileNotFoundError:
        return None


def record_violation(mode: int) -> None:
    with open(marker, "w", encoding="utf-8") as handle:
        handle.write(f"observed mode {oct(mode)}\\n")
    raise SystemExit(0)


observed = False
# The monitor lives exactly as long as the role run: the parent writes the
# stop file in its `finally` block, so this loop cannot outlive the playbook.
while not os.path.exists(stop_file):
    # Poll gently: the fixture holds auth.json for 0.3 s, so a 5 ms interval
    # still catches any readable window without competing with Ansible.
    time.sleep(0.005)
    mode = observe()
    if mode is None:
        continue
    observed = True
    if mode & 0o077:
        record_violation(mode)
# The role can finish between polls, so check once more after the stop signal
# rather than reporting a credential that exists as never observed.
mode = observe()
if mode is not None:
    observed = True
    if mode & 0o077:
        record_violation(mode)
if not observed:
    with open(marker, "w", encoding="utf-8") as handle:
        handle.write("auth.json was never observed\\n")
    raise SystemExit(2)
raise SystemExit(0)
"""


def _communicate_all_or_fail(
    processes: list[subprocess.Popen[str]], timeout: float
) -> list[tuple[str, str]]:
    """Read every process or terminate them deterministically.

    The timeout is shared across the whole group rather than applied to each
    process in turn, so a slow first run cannot starve the second of its
    budget. On timeout every process is killed; the enclosing ``with`` block
    then reaps them.
    """
    deadline = time.monotonic() + timeout
    try:
        return [
            process.communicate(timeout=max(deadline - time.monotonic(), 0.0))
            for process in processes
        ]
    except subprocess.TimeoutExpired as exc:
        for process in processes:
            process.kill()
        msg = "Concurrent role run did not complete within the timeout"
        raise AssertionError(msg) from exc


def _prepare_two(configs: list[RoleRunConfig]) -> list[tuple[Path, dict[str, str]]]:
    """Create the fixtures for two role runs that start together."""
    prepared = []
    for config in configs:
        config.tmp_path.mkdir(parents=True, exist_ok=True)
        prepared.append(prepare_role_run(config))
    return prepared


def _run_monitored[T](
    auth_file: Path,
    marker: Path,
    stop_file: Path,
    run: cabc.Callable[[], T],
) -> tuple[T, int, str, str]:
    """Run *run* while the permission monitor observes *auth_file*.

    Returns
    -------
    tuple[T, int, str, str]
        The wrapped call's own result, then the monitor's return code and its
        captured standard output and standard error.
    """
    with subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            _PERMISSION_MONITOR,
            str(auth_file),
            str(marker),
            str(stop_file),
        ],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as monitor:
        try:
            result = run()
        finally:
            stop_file.write_text("stop\n", encoding="utf-8")
            monitor_stdout, monitor_stderr = monitor.communicate(timeout=30)
    return result, monitor.returncode, monitor_stdout, monitor_stderr


def _run_two(
    prepared: list[tuple[Path, dict[str, str]]],
) -> tuple[list[subprocess.Popen[str]], list[tuple[str, str]]]:
    """Launch both prepared playbooks together and collect their output.

    Returns
    -------
    tuple[list[subprocess.Popen[str]], list[tuple[str, str]]]
        The exited processes, whose ``returncode`` survives the context
        manager, and each one's captured ``(stdout, stderr)`` pair.
    """
    with (
        subprocess.Popen(
            ansible_playbook_argv(prepared[0][0]),
            env=prepared[0][1],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            umask=0o022,
        ) as first,
        subprocess.Popen(
            ansible_playbook_argv(prepared[1][0]),
            env=prepared[1][1],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            umask=0o022,
        ) as second,
    ):
        processes = [first, second]
        outputs = _communicate_all_or_fail(processes, timeout=180)
    return processes, outputs


def test_auth_json_permissions_under_concurrent_execution(tmp_path: Path) -> None:
    """Concurrent role runs must each leave auth.json at mode 0600."""
    configs = [
        RoleRunConfig(
            tmp_path=tmp_path / f"run-{index}",
            home_dir=tmp_path / f"run-{index}" / "home",
            release_root=tmp_path / f"run-{index}" / "releases",
            api_key=f"SI_SECRET_APIKEY_CONCURRENT_{index}",
        )
        for index in range(2)
    ]
    processes, outputs = _run_two(_prepare_two(configs))

    for index, (process, (stdout, stderr)) in enumerate(
        zip(processes, outputs, strict=True)
    ):
        assert process.returncode == 0, (
            f"concurrent role run {index} failed: stdout={stdout!r} stderr={stderr!r}"
        )
        auth_file = configs[index].home_dir / ".coderabbit" / "auth.json"
        assert auth_file.is_file(), (
            f"concurrent role run {index} did not create auth.json"
        )
        auth_mode = stat.S_IMODE(auth_file.stat().st_mode)
        assert auth_mode == 0o600, (
            f"concurrent role run {index} left auth.json at {oct(auth_mode)}, "
            "expected 0600"
        )


def _prepare_shared_home(tmp_path: Path) -> tuple[Path, list[RoleRunConfig]]:
    """Install the CLI once, then point two authenticated runs at one home.

    Returns
    -------
    tuple[Path, list[RoleRunConfig]]
        The shared home's ``.coderabbit`` directory and the two run
        configurations that will authenticate against it together.
    """
    home_dir = tmp_path / "home"
    install_tmp = tmp_path / "install"
    install_tmp.mkdir(parents=True)
    install_result = run_role(
        RoleRunConfig(
            tmp_path=install_tmp,
            home_dir=home_dir,
            release_root=tmp_path / "releases",
            api_key=None,
        )
    )
    assert install_result.returncode == 0, (
        f"installing the CLI without authentication failed: "
        f"{install_result.stderr}{install_result.stdout}"
    )
    auth_dir = home_dir / ".coderabbit"
    auth_dir.mkdir(mode=0o700, exist_ok=True)
    (auth_dir / ".await-peer").touch()
    configs = [
        RoleRunConfig(
            tmp_path=tmp_path / f"run-{index}",
            home_dir=home_dir,
            release_root=tmp_path / f"releases-{index}",
            api_key=f"SI_SECRET_APIKEY_SHARED_{index}",
        )
        for index in range(2)
    ]
    return auth_dir, configs


def test_two_runs_sharing_one_home_keep_auth_json_private(tmp_path: Path) -> None:
    """Two simultaneous authentications of one home must both stay private.

    The fake CLI waits for its peer before publishing and fails rather than
    proceeding alone, so both role runs are inside the auth task while
    ``auth.json`` is still absent. It records the credential's mode at
    creation time, which a polling monitor could miss, and the assertions
    require two recorded attempts and cover every one of them. The permission
    monitor watches the credential for the whole pair of runs.
    """
    auth_dir, configs = _prepare_shared_home(tmp_path)
    marker = tmp_path / "permission-violation"
    stop_file = tmp_path / "monitor-stop"
    (processes, outputs), monitor_rc, monitor_stdout, monitor_stderr = _run_monitored(
        auth_dir / "auth.json",
        marker,
        stop_file,
        lambda: _run_two(_prepare_two(configs)),
    )

    for index, (process, (stdout, stderr)) in enumerate(
        zip(processes, outputs, strict=True)
    ):
        assert process.returncode == 0, (
            f"shared-home role run {index} failed: stdout={stdout!r} stderr={stderr!r}"
        )
    auth_file = auth_dir / "auth.json"
    assert auth_file.is_file(), "the shared home must end with auth.json"
    auth_mode = stat.S_IMODE(auth_file.stat().st_mode)
    assert auth_mode == 0o600, (
        f"the shared home left auth.json at {oct(auth_mode)}, expected 0600"
    )

    creation_modes = (
        (auth_dir / "creation-modes.txt").read_text(encoding="utf-8").split()
    )
    assert len(creation_modes) == 2, (
        "both simultaneous attempts must create the credential; "
        f"observed {creation_modes}"
    )
    assert set(creation_modes) == {"600"}, (
        "every authentication attempt must create the credential private; "
        f"observed {creation_modes}"
    )
    assert monitor_rc == 0, (
        "permission monitor did not complete cleanly during concurrent runs: "
        f"stdout={monitor_stdout!r} stderr={monitor_stderr!r}"
    )
    assert not marker.exists(), (
        "auth.json was group- or world-readable during concurrent runs: "
        f"{marker.read_text(encoding='utf-8')}"
    )


def test_auth_json_is_never_group_or_world_readable_during_creation(
    tmp_path: Path,
) -> None:
    """A permission monitor must never observe a readable auth.json.

    The monitor polls the credential path while the role runs and records a
    marker if group or other permission bits ever appear. This catches the
    transient window that a post-run ``stat`` cannot see. Its lifetime is the
    role run itself, so a slow playbook cannot end the monitor early and be
    reported as never having created the credential.
    """
    home_dir = tmp_path / "home"
    config = RoleRunConfig(
        tmp_path=tmp_path,
        home_dir=home_dir,
        release_root=tmp_path / "releases",
        api_key="SI_SECRET_APIKEY_MONITOR",
    )
    playbook, env = prepare_role_run(config)
    auth_file = home_dir / ".coderabbit" / "auth.json"
    marker = tmp_path / "permission-violation"
    stop_file = tmp_path / "monitor-stop"
    result, monitor_rc, monitor_stdout, monitor_stderr = _run_monitored(
        auth_file,
        marker,
        stop_file,
        lambda: run_ansible_playbook(playbook, env),
    )

    assert result.returncode == 0, result.stderr + result.stdout
    assert monitor_rc == 0, (
        "permission monitor did not complete cleanly: "
        f"stdout={monitor_stdout!r} stderr={monitor_stderr!r}"
    )
    assert not marker.exists(), (
        "auth.json was group- or world-readable during creation: "
        f"{marker.read_text(encoding='utf-8')}"
    )
    auth_mode = stat.S_IMODE(auth_file.stat().st_mode)
    assert auth_mode == 0o600, f"expected auth.json mode 0600, got {oct(auth_mode)}"
