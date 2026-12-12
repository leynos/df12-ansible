"""Behavioural security tests for the coderabbit_cli ACL guard.

The shared role-run harness and the fake CLI live in
``coderabbit_cli_role_test_utils.py``; these tests drive the shipped probe
script and the role itself against directories with real POSIX ACLs.
"""

from __future__ import annotations

import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from coderabbit_acl_test_utils import path_without_a_tool, require_acl_tools
from coderabbit_cli_role_test_utils import (
    RoleRunConfig,
    prepare_role_run,
    run_ansible_playbook,
)
from coderabbit_cli_test_utils import CODERABBIT_TASKS
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st


def test_coderabbit_cli_role_clears_an_inherited_default_acl(
    tmp_path: Path,
) -> None:
    """A default ACL on the home must not make auth.json group-readable.

    ``chmod`` on ``.coderabbit`` leaves a default ACL inherited from the home
    directory in place, and that default overrides ``umask 077`` when the CLI
    creates the credential. The role must clear the inherited entries before
    authentication.
    """
    setfacl, getfacl = require_acl_tools()

    home_dir = tmp_path / "home"
    config = RoleRunConfig(
        tmp_path=tmp_path,
        home_dir=home_dir,
        release_root=tmp_path / "releases",
        api_key="behaviour-token",
    )
    playbook, env = prepare_role_run(config)
    subprocess.run(
        [
            setfacl,
            "-m",
            "d:u::rwx",
            "-m",
            "d:g::rwx",
            "-m",
            "d:o::rx",
            str(home_dir),
        ],
        check=True,
    )

    result = run_ansible_playbook(playbook, env)

    assert result.returncode == 0, result.stderr + result.stdout
    auth_file = home_dir / ".coderabbit" / "auth.json"
    auth_mode = stat.S_IMODE(auth_file.stat().st_mode)
    assert auth_mode == 0o600, (
        f"an inherited default ACL leaked into auth.json: mode {oct(auth_mode)}"
    )
    listing = subprocess.run(
        [getfacl, "-p", str(home_dir / ".coderabbit")],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert "default:" not in listing, (
        "the role must clear inherited default ACL entries from .coderabbit"
    )


def _probe_command(base: Path) -> list[str]:
    """Return the shipped probe script invocation for *base*."""
    script = CODERABBIT_TASKS.parent.parent / "files" / "acl_probe.sh"
    return ["/bin/sh", str(script), str(base)]


def _probe(base: Path) -> subprocess.CompletedProcess[str]:
    """Run the shipped probe script and capture its result."""
    return subprocess.run(
        _probe_command(base),
        check=False,
        capture_output=True,
        text=True,
    )


def test_acl_probe_skips_a_stale_file_and_detects_default_acls(
    tmp_path: Path,
) -> None:
    """A stale probe must not mask an inherited default ACL.

    ``setfacl`` may be unavailable, so the clear step is best-effort and the
    probe is the guarantee. This runs the shipped probe with a stale file
    occupying the first candidate name: the probe must take the next name and
    report the permissive mode the role refuses.
    """
    setfacl, _ = require_acl_tools()
    subprocess.run(
        [setfacl, "-m", "d:u::rwx", "-m", "d:g::rwx", "-m", "d:o::rx", str(tmp_path)],
        check=True,
    )
    auth_dir = tmp_path / "auth"
    auth_dir.mkdir()
    auth_dir.chmod(0o700)
    (auth_dir / ".acl-probe.0").touch(mode=0o600)

    probe = _probe(auth_dir / ".acl-probe")

    assert probe.returncode == 0, probe.stderr
    mode, chosen = probe.stdout.split()
    assert Path(chosen).name == ".acl-probe.1", (
        "an exclusive probe must skip the stale name rather than reopen it"
    )
    assert int(mode, 8) & 0o077, (
        "the probe must expose the inherited default ACL that the role refuses"
    )


def test_acl_probe_refuses_an_unreadable_mode(tmp_path: Path) -> None:
    """A failed mode measurement must refuse rather than report an empty mode.

    ``stat`` is hidden from ``PATH`` while ``rm`` remains available, so the
    probe is created and deleted but its mode cannot be read. An empty mode
    must never reach the role, where Jinja would convert it to zero.
    """
    rm = shutil.which("rm")
    assert rm is not None, "the test needs rm to stand in for a partial PATH"
    bin_dir = tmp_path / "no-stat-bin"
    bin_dir.mkdir()
    (bin_dir / "rm").symlink_to(rm)
    auth_dir = tmp_path / "auth"
    auth_dir.mkdir()

    failed = subprocess.run(
        _probe_command(auth_dir / ".acl-probe"),
        check=False,
        capture_output=True,
        text=True,
        env={"PATH": str(bin_dir)},
    )

    assert failed.returncode != 0, "an unreadable mode must fail the probe"
    assert "could not read the mode" in failed.stderr, (
        f"the diagnostic must name the unreadable mode: {failed.stderr!r}"
    )
    assert not list(auth_dir.glob(".acl-probe.*")), (
        "the probe file must be removed even when its mode cannot be read"
    )


def test_acl_probe_refuses_when_it_cannot_remove_the_file(tmp_path: Path) -> None:
    """A probe that cannot delete itself must fail rather than leak names."""
    stat = shutil.which("stat")
    assert stat is not None, "the test needs stat to measure the probe"
    bin_dir = tmp_path / "no-rm-bin"
    bin_dir.mkdir()
    (bin_dir / "stat").symlink_to(stat)
    auth_dir = tmp_path / "auth"
    auth_dir.mkdir()

    failed = subprocess.run(
        _probe_command(auth_dir / ".acl-probe"),
        check=False,
        capture_output=True,
        text=True,
        env={"PATH": str(bin_dir)},
    )

    assert failed.returncode != 0, "a probe left behind must fail"
    assert "could not remove the ACL probe" in failed.stderr, (
        f"the diagnostic must name the removal failure: {failed.stderr!r}"
    )


def test_acl_probe_reports_name_exhaustion(tmp_path: Path) -> None:
    """A fully occupied probe range must name itself and how to clear it."""
    auth_dir = tmp_path / "auth"
    auth_dir.mkdir()
    for index in range(10):
        (auth_dir / f".acl-probe.{index}").touch()

    exhausted = _probe(auth_dir / ".acl-probe")

    assert exhausted.returncode != 0, (
        "the probe must refuse rather than reuse a stale file"
    )
    assert "coderabbit-cli-auth-acl" in exhausted.stderr, (
        "probe-name exhaustion must report its own diagnostic, got "
        f"{exhausted.stderr!r}"
    )
    assert ".acl-probe.0" in exhausted.stderr and ".acl-probe.9" in exhausted.stderr, (
        "the diagnostic must name both ends of the occupied probe range"
    )
    assert "remove those files" in exhausted.stderr, (
        "the diagnostic must say how to clear the stale probes"
    )


def test_acl_probe_distinguishes_a_creation_failure(tmp_path: Path) -> None:
    """A filesystem error must not be reported as a stale-name collision.

    The parent directory is absent rather than merely unwritable: a test
    process holding ``CAP_DAC_OVERRIDE`` can still create files in a
    ``0500`` directory, but no process can create one under a missing parent.
    """
    missing_parent = tmp_path / "missing" / "auth"

    failed = _probe(missing_parent / ".acl-probe")

    assert failed.returncode != 0, "a probe under a missing parent directory must fail"
    assert "could not create the ACL probe" in failed.stderr, (
        f"a creation failure must report the actual failure, got {failed.stderr!r}"
    )
    assert "already taken" not in failed.stderr, (
        "a creation failure must not be reported as probe-name exhaustion"
    )


@settings(
    max_examples=40,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(existing=st.sets(st.integers(min_value=0, max_value=9)))
def test_acl_probe_chooses_the_lowest_free_name(
    tmp_path: Path, existing: set[int]
) -> None:
    """The probe must take the lowest free name and exhaust only at ten.

    Pre-created names stand in for probes left by interrupted runs. The probe
    must skip exactly those and choose the lowest remaining index, and it must
    report exhaustion only when every name is taken.
    """
    auth_dir = Path(tempfile.mkdtemp(dir=tmp_path))
    for index in existing:
        (auth_dir / f".acl-probe.{index}").touch(mode=0o644)

    probe = _probe(auth_dir / ".acl-probe")

    if len(existing) == 10:
        assert probe.returncode != 0, "a full range must report exhaustion"
        assert "already taken" in probe.stderr, (
            f"the exhaustion diagnostic must say the names are taken: {probe.stderr!r}"
        )
        return
    assert probe.returncode == 0, probe.stderr
    mode, chosen = probe.stdout.split()
    expected = next(index for index in range(10) if index not in existing)
    assert Path(chosen).name == f".acl-probe.{expected}", (
        f"the probe must take the lowest free name, expected .acl-probe.{expected}"
    )
    assert mode == "600", "a fresh create must use the restrictive umask"


def _run_role_without_tool(
    tmp_path: Path, setfacl: str, hidden: str
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Apply the role under a permissive ACL with *hidden* removed from PATH.

    Returns
    -------
    tuple[subprocess.CompletedProcess[str], Path]
        The playbook result and the credential path the role would create.
    """
    home_dir = tmp_path / "home"
    config = RoleRunConfig(
        tmp_path=tmp_path,
        home_dir=home_dir,
        release_root=tmp_path / "releases",
        api_key="behaviour-token",
    )
    playbook, env = prepare_role_run(config)
    subprocess.run(
        [
            setfacl,
            "-m",
            "d:u::rwx",
            "-m",
            "d:g::rwx",
            "-m",
            "d:o::rx",
            str(home_dir),
        ],
        check=True,
    )
    restricted = dict(env)
    restricted["PATH"] = path_without_a_tool(tmp_path, hidden)
    result = run_ansible_playbook(playbook, restricted)
    return result, home_dir / ".coderabbit" / "auth.json"


def test_coderabbit_cli_role_refuses_an_unclearable_default_acl(
    tmp_path: Path,
) -> None:
    """The role must fail, and write no credential, when the ACL cannot clear.

    ``setfacl`` is hidden from ``PATH`` while the home directory carries a
    permissive default ACL, so the probe keeps reporting a group- and
    world-readable creation mode.
    """
    setfacl, _ = require_acl_tools()

    result, auth_file = _run_role_without_tool(tmp_path, setfacl, "setfacl")

    assert result.returncode != 0, "the role must refuse a default ACL it cannot clear"
    assert "[coderabbit-cli-auth-acl]" in result.stdout + result.stderr, (
        "the refusal must carry the ACL diagnostic"
    )
    assert not auth_file.exists(), (
        "the role must not create a credential while the ACL is permissive"
    )


def test_coderabbit_cli_role_refuses_an_unreadable_mode_at_role_level(
    tmp_path: Path,
) -> None:
    """The role must not authenticate when the probe cannot read a mode."""
    setfacl, _ = require_acl_tools()

    result, auth_file = _run_role_without_tool(tmp_path, setfacl, "stat")

    assert result.returncode != 0, (
        "the role must stop when the probe cannot read a mode"
    )
    assert "[coderabbit-cli-auth-acl]" in result.stdout + result.stderr, (
        "the failure must carry the ACL diagnostic"
    )
    assert not auth_file.exists(), (
        "authentication must not run without a readable probe mode"
    )
