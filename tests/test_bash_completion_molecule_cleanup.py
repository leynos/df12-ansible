"""Cancellation tests for the bash-completion Molecule Makefile workflow."""

import os
import signal
import stat
import subprocess
import time
from pathlib import Path

import pytest
from coderabbit_cli_test_utils import REPO_ROOT

# The deadline bounds a hung workflow, not the prologue. The aggregate
# `molecule` target fingerprints the toolchain before it schedules anything,
# and with its two probes launching `uv run --locked` that prologue measured
# 6.2-7.0 s on an idle host, so ten seconds failed on a loaded machine. The
# test now stubs the probe runners, leaving only the lock-freshness check and
# the summary render, but the deadline keeps its margin: a slow host is not
# the defect this test exists to catch.
READY_TIMEOUT_SECONDS = 60
# Cancellation itself is what this test bounds. It stays tight because a
# shutdown that has to wait is the defect under test.
PROCESS_TIMEOUT_SECONDS = 10


def _write_executable(path: Path, content: str) -> None:
    """Write an executable test-double script at *path*."""
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _install_fake_molecule_tools(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Create controllable Molecule and pytest stand-ins for Makefile testing."""
    ready = tmp_path / "ready"
    molecule = tmp_path / "molecule"
    behaviour = tmp_path / "pytest"
    # GNU Make may leave SIGINT ignored in recipe children. These Python
    # stand-ins reset it so the test exercises scheduler forwarding, not the
    # shell's inherited signal disposition.
    _write_executable(
        molecule,
        "#!/usr/bin/env python3\n"
        "import os\n"
        "import signal\n"
        "import sys\n"
        "import time\n"
        "from pathlib import Path\n"
        "\n"
        "signal.signal(signal.SIGINT, signal.SIG_DFL)\n"
        "signal.signal(signal.SIGTERM, signal.SIG_DFL)\n"
        "\n"
        'if Path.cwd() != Path(os.environ["FAKE_ROLE_DIRECTORY"]):\n'
        "    raise SystemExit(0)\n"
        "arguments = sys.argv[1:]\n"
        'if arguments and arguments[0] == "destroy":\n'
        '    with Path(os.environ["FAKE_LOG"]).open("a", encoding="utf-8") as log:\n'
        '        log.write("destroy\\n")\n'
        'elif arguments and arguments[0] == "test" and "--destroy=never" in arguments:\n'
        '    with Path(os.environ["FAKE_LOG"]).open("a", encoding="utf-8") as log:\n'
        '        log.write("provisioning-start\\n")\n'
        '    if os.environ["FAKE_STAGE"] == "provisioning":\n'
        '        Path(os.environ["FAKE_READY"]).touch()\n'
        "        while True:\n"
        "            time.sleep(1)\n",
    )
    # The shared runner also executes preflight, before any instance exists.
    # Only its live-suite invocation may release the cancellation test.
    _write_executable(
        behaviour,
        "#!/usr/bin/env python3\n"
        "import os\n"
        "import signal\n"
        "import sys\n"
        "import time\n"
        "from pathlib import Path\n"
        "\n"
        "signal.signal(signal.SIGINT, signal.SIG_DFL)\n"
        "signal.signal(signal.SIGTERM, signal.SIG_DFL)\n"
        'if len(sys.argv) > 2 and sys.argv[2] == "tests/fixtures/bdd_compatibility/steps.py":\n'
        '    with Path(os.environ["FAKE_LOG"]).open("a", encoding="utf-8") as log:\n'
        '        log.write("bdd-smoke\\n")\n'
        "    raise SystemExit(0)\n"
        'with Path(os.environ["FAKE_LOG"]).open("a", encoding="utf-8") as log:\n'
        '    log.write("behaviour-start\\n")\n'
        'Path(os.environ["FAKE_READY"]).touch()\n'
        "while True:\n"
        "    time.sleep(1)\n",
    )
    return molecule, behaviour, ready


def _wait_for_ready(process: subprocess.Popen[str], ready: Path) -> None:
    """Wait for a controlled workflow stage or fail with its captured output."""
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    reached_ready_stage = False
    try:
        while not ready.exists() and time.monotonic() < deadline:
            if process.poll() is not None:
                stdout, stderr = process.communicate()
                msg = (
                    "the Molecule workflow exited before reaching the interruptible "
                    f"stage: stdout={stdout!r} stderr={stderr!r}"
                )
                raise AssertionError(msg)
            time.sleep(0.05)
        assert ready.exists(), (
            "the Molecule workflow must reach the interruptible stage"
        )
        reached_ready_stage = True
    finally:
        if not reached_ready_stage and process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            process.communicate()


@pytest.mark.parametrize("stage", ["provisioning", "behaviour"])
@pytest.mark.parametrize("interrupt", [signal.SIGINT, signal.SIGTERM])
def test_bash_completion_molecule_cleanup_handles_cancellation_once(
    tmp_path: Path,
    stage: str,
    interrupt: signal.Signals,
) -> None:
    """Interrupting provisioning or behaviour must destroy the instance once."""
    molecule, behaviour, ready = _install_fake_molecule_tools(tmp_path)
    log = tmp_path / "invocations.log"
    environment = os.environ | {
        "FAKE_LOG": str(log),
        "FAKE_READY": str(ready),
        "FAKE_ROLE_DIRECTORY": str(
            REPO_ROOT
            / "ansible/ansible_collections/df12/workstation/roles/bash_completion"
        ),
        "FAKE_STAGE": stage,
    }
    # Drive the aggregate `molecule` target so the scheduler owns cancellation
    # cleanup, but pin the scheduler to the scenario under test. Without these
    # overrides the aggregate target installs Galaxy dependencies over the
    # network and queues seventeen scenarios before bash-completion, which makes
    # the readiness assertion depend on unrelated scheduling and connectivity.
    #
    # The toolchain overrides join those for their own reason: the target now
    # materializes the two locked toolchain projects and probes each through
    # `uv run --locked` before it schedules anything, and a cancellation test
    # must not spend two `uv sync` runs and two uv launches first. Stubbing
    # `MOLECULE_BDD_RUN` cannot reach the behaviour stage, which this test
    # supplies whole through `MOLECULE_BDD_PYTEST`. The verify and summary
    # steps still run, and neither launches uv.
    with subprocess.Popen(
        [
            "make",
            "--no-print-directory",
            "molecule",
            f"MOLECULE={molecule}",
            f"MOLECULE_BDD_PYTEST={behaviour}",
            "ANSIBLE_GALAXY=true",
            "MOLECULE_TOOLCHAIN_SETUP=true",
            "MOLECULE_TOOLCHAIN_RUN=true",
            "MOLECULE_BDD_RUN=true",
            "MOLECULE_SCENARIO_TARGETS=molecule-scenario-bash-completion-rocky10",
            "MOLECULE_JOBS=1",
        ],
        cwd=REPO_ROOT,
        env=environment,
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            _wait_for_ready(process, ready)
            os.killpg(process.pid, interrupt)
            stdout, stderr = process.communicate(timeout=PROCESS_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as exc:
            os.killpg(process.pid, signal.SIGKILL)
            stdout, stderr = process.communicate()
            msg = (
                "the Molecule workflow did not stop after cancellation: "
                f"stdout={stdout!r} stderr={stderr!r}"
            )
            raise AssertionError(msg) from exc

    assert process.returncode not in {0, None}, (
        "interrupting the Molecule workflow must stop it with a nonzero status"
    )
    events = log.read_text(encoding="utf-8").splitlines()
    assert events[0] == "bdd-smoke", (
        "the compatibility preflight must finish before a live scenario starts"
    )
    assert events.count("bdd-smoke") == 1, "the preflight must run once per gate"
    marker = f"{stage}-start"
    assert marker in events, f"the {stage} stage must begin before cancellation"
    post_interrupt_events = events[events.index(marker) + 1 :]
    assert post_interrupt_events.count("destroy") == 1, (
        "cancellation must destroy the live bash-completion instance exactly once"
    )
