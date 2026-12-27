"""Behaviour of the shipped ACL probe script on its own.

The role runs `acl_probe.sh` to expose inherited default ACLs. These tests run
the script directly: concurrent runs sharing one home, stale probe files,
unreadable modes, name exhaustion and creation failures.
"""

from __future__ import annotations

import concurrent.futures
import shutil
import subprocess
import tempfile
from pathlib import Path

from coderabbit_acl_test_utils import require_acl_tools
from coderabbit_cli_test_utils import CODERABBIT_TASKS
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st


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


def test_concurrent_probes_never_fail_each_other(tmp_path: Path) -> None:
    """Role runs sharing one home probe it together without failing.

    A peer can create the first probe name, make this run's create fail, and
    delete it again before the existence check. Four workers probing one base
    in a loop reproduce that window within a few hundred runs, so a script that
    reads it as a real failure fails here.
    """
    base = tmp_path / ".acl-probe"

    def hammer() -> list[str]:
        """Probe repeatedly and return every failure's message."""
        failures = []
        for _ in range(250):
            result = _probe(base)
            if result.returncode != 0:
                failures.append(result.stderr)
        return failures

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = [
            future.result() for future in [pool.submit(hammer) for _ in range(4)]
        ]

    failures = [message for outcome in outcomes for message in outcome]
    assert not failures, f"{len(failures)} concurrent probes failed: {failures[:1]}"


def test_a_name_that_never_exists_but_cannot_be_created_fails_after_a_bound(
    tmp_path: Path,
) -> None:
    """A create that fails on a name that is also absent is retried, then fails.

    A dangling symlink is the controlled form of the peer's race: the exclusive
    create fails on it, yet `[ -e ]` follows the link and finds nothing, which
    is exactly the "failed create, absent name" sequence. Nothing ever clears
    it, so the probe must give up with its create diagnostic rather than loop
    forever or advance past the name as if it were taken. The interleaving in
    which a peer clears the name mid-retry cannot be forced from outside the
    script, so the stress test above covers that outcome and this one pins the
    bound.
    """
    base = tmp_path / ".acl-probe"
    (tmp_path / ".acl-probe.0").symlink_to(tmp_path / "nowhere")

    result = subprocess.run(
        _probe_command(base),
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode != 0, "an uncreatable probe must fail the script"
    assert "could not create the ACL probe" in result.stderr, result.stderr
    assert ".acl-probe.0" in result.stderr, (
        "the diagnostic must name the name that could not be created"
    )
    assert not (tmp_path / ".acl-probe.1").exists(), (
        "an absent name must never be treated as taken"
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
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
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
