"""Compiles that start while the admission role changes the installed package.

The compiler adapters are the links Cargo runs for every `rustc` invocation, so
an upgrade or a rollback must never leave one missing or half-built. The `uv`
stand-in follows uv 0.11's order for a forced reinstall and probes the adapters
between its steps; a loop runs them alongside the role as well.
"""

from __future__ import annotations

import subprocess
import threading
import typing as typ

from admission_package_install import install_vars, run

if typ.TYPE_CHECKING:
    from pathlib import Path

    from role_harness import RoleHarness

OTHER_REV = "0123456789abcdef0123456789abcdef01234567"
ADAPTERS = ("build-limits-rustc", "build-limits-rustdoc")


def compile_until(
    bin_dir: Path, stop: threading.Event, failures: list[str], attempts: list[str]
) -> None:
    """Run the adapters one after another until *stop* is set."""
    while not stop.is_set():
        for adapter in ADAPTERS:
            attempts.append(adapter)
            try:
                done = subprocess.run([bin_dir / adapter], check=False)
            except OSError as error:
                failures.append(f"{adapter}: {error.strerror}")
            else:
                if done.returncode != 0:
                    failures.append(f"{adapter}: exit {done.returncode}")


def test_compiles_keep_starting_across_an_upgrade_and_a_rollback(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """No compile fails while the role moves the pin forward and back again."""
    pinned = install_vars(tmp_path)
    assert run(install_harness, pinned).is_successful(), "the first install"
    bin_dir = tmp_path / "home/.local/bin"
    stop = threading.Event()
    failures: list[str] = []
    attempts: list[str] = []
    # The stand-in probes both adapters between its steps, present or not.
    (bin_dir / "require-adapters").touch()
    loop = threading.Thread(
        target=compile_until, args=(bin_dir, stop, failures, attempts)
    )
    loop.start()
    try:
        before = len(attempts)
        upgraded = run(install_harness, {**pinned, "admission_package_rev": OTHER_REV})
        between = len(attempts)
        rolled_back = run(install_harness, pinned)
        after = len(attempts)
    finally:
        stop.set()
        loop.join()

    assert upgraded.is_successful(), upgraded
    assert rolled_back.is_successful(), rolled_back
    probes = bin_dir / "probe.log"
    assert not probes.exists(), probes.read_text(encoding="utf-8")
    assert before < between < after, "compiles ran during both moves"
    assert not failures, f"{len(failures)} compiles failed: {failures[:4]}"
