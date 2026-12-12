"""Guard-rail tests for handwritten scheduler invocations.

Production only ever drives the scheduler through the Makefile, so these tests
pin the behaviour that keeps a handwritten invocation safe: unschedulable
targets are rejected, lossy instance identities stay distinct, a path-bearing
target never reaches the telemetry stream, and only the adapters name Make's
arguments and environment variables.

The invocation that runs two scenarios end to end is also the only place the
real composition root names a log directory, so it doubles as where telemetry
retention is provable: the retained telemetry has to appear beside the logs it
describes, into a directory nothing has created yet.
"""

import importlib
import subprocess
import sys
import types
from pathlib import Path

import pytest
from ci_molecule_profile import collect_gate_evidence
from ci_run_inventory import scenario_inventory
from molecule_scenario_policy import MAX_IDENTIFIER_LENGTH, bounded_identifier
from molecule_scenario_telemetry_retention import TELEMETRY_FILE_NAME
from molecule_scheduler_fakes import ScenarioSpec
from molecule_scheduler_simulation import Simulation

SCRIPTS_DIRECTORY = Path(__file__).resolve().parents[1]
RUNNER = SCRIPTS_DIRECTORY / "molecule_scenario_runner.py"
TRUNCATED_IDENTITY = "developer-very-long-branch-name-that-needs-truncation"
# A target an operator can type but the Makefile never produces: the scheduler
# accepts it, so its identity must still be bounded before it is reported.
PATH_BEARING_TARGET = "molecule-scenario-../../etc/passwd"
MOLECULE_STATE_VARIABLE = "MOLECULE_EPHEMERAL_DIRECTORY"


@pytest.mark.parametrize(
    ("arguments", "expected_message"),
    [
        (("--jobs", "0", "molecule-scenario-a"), "must be at least one"),
        (("--jobs", "many", "molecule-scenario-a"), "argument --jobs"),
        (("molecule-scenario-a", "molecule-scenario-a"), "duplicate targets"),
        (("molecule-cleanup-a",), "targets must start with molecule-scenario-"),
    ],
)
def test_runner_rejects_unschedulable_invocations(
    tmp_path: Path,
    arguments: tuple[str, ...],
    expected_message: str,
) -> None:
    """Unusable job counts and foreign targets must fail before any work starts."""
    result = subprocess.run(
        [
            sys.executable,
            str(RUNNER),
            "--run-suffix",
            "test-run-123",
            "--log-directory",
            str(tmp_path / "logs"),
            *arguments,
        ],
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 2, result.stderr
    assert expected_message in result.stderr, result.stderr


RECORDING_MAKE_TEMPLATE = '''#!%s
"""Record one Make invocation and succeed."""

import os
import sys

suffix = os.environ["MOLECULE_INSTANCE_SUFFIX"]
with open(%r, "a", encoding="utf-8") as log_file:
    log_file.write(sys.argv[-1] + " suffix=" + suffix + "\\n")
'''


def _write_recording_make(tmp_path: Path) -> Path:
    """Write a fake Make executable that records each invocation and succeeds."""
    executable = tmp_path / "recording-make"
    invocation_log = tmp_path / "make-invocations.log"
    executable.write_text(
        RECORDING_MAKE_TEMPLATE % (sys.executable, str(invocation_log)),
        encoding="utf-8",
    )
    executable.chmod(0o755)
    return executable


def test_runner_accepts_a_positive_job_count(tmp_path: Path) -> None:
    """A valid positive job count must run every requested scenario."""
    log_directory = tmp_path / "logs"
    make = _write_recording_make(tmp_path)
    result = subprocess.run(
        [
            sys.executable,
            str(RUNNER),
            "--jobs",
            "2",
            "--run-suffix",
            "test-run-123",
            "--log-directory",
            str(log_directory),
            "--make",
            str(make),
            "molecule-scenario-packages-rocky10",
            "molecule-scenario-system-rocky10",
        ],
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    invocations = sorted(
        (tmp_path / "make-invocations.log").read_text(encoding="utf-8").splitlines()
    )
    targets = [invocation.split(" suffix=")[0] for invocation in invocations]
    assert targets == [
        "molecule-scenario-packages-rocky10",
        "molecule-scenario-system-rocky10",
    ], invocations
    suffixes = [invocation.split(" suffix=")[1] for invocation in invocations]
    assert all(suffixes), f"every scenario must export a suffix, got {invocations}"
    assert len(set(suffixes)) == len(suffixes), (
        f"each scenario must get its own instance suffix, got {invocations}"
    )
    retained = sorted(path.name for path in log_directory.iterdir())
    scenario_logs = [name for name in retained if name.endswith(".log")]

    assert scenario_logs == [
        "molecule-scenario-packages-rocky10.log",
        "molecule-scenario-system-rocky10.log",
    ], "each scheduled scenario must retain its own log"
    # This runner invocation is also the only place the real composition root
    # names the run's log directory, so it is where retention is provable
    # end to end: the telemetry file has to land beside the logs it describes.
    # Nothing else creates the directory before the sink opens it here, so a
    # sink that assumed its parent existed would report the file unavailable
    # and this assertion would be the one to notice.
    assert TELEMETRY_FILE_NAME in retained, (
        f"the retained telemetry must sit beside the scenario logs; the run "
        f"retained {retained}"
    )
    _assert_the_retained_telemetry_describes_the_run(log_directory)


def _assert_the_retained_telemetry_describes_the_run(log_directory: Path) -> None:
    """Read the run back through the readers the published evidence uses.

    A file that exists could still hold nothing the readers can use: events
    sent only to standard error would leave it empty, and the profile would
    then lack every scenario duration and the fingerprint its inventory.
    """
    scheduled = (
        "molecule-scenario-packages-rocky10",
        "molecule-scenario-system-rocky10",
    )
    evidence = collect_gate_evidence(log_directory, "test-run-123")

    assert scenario_inventory(log_directory, "test-run-123") == scheduled, (
        "the inventory must list this run's scenarios in scheduled order"
    )
    assert [(reading.target, reading.outcome) for reading in evidence.readings] == [
        (target, "success") for target in scheduled
    ], "each scenario's recorded outcome must reach the profile"
    assert all(
        reading.profile.process_seconds is not None for reading in evidence.readings
    ), "each scenario's process duration must reach the profile"
    assert evidence.run_seconds is not None, "the run's duration must be retained"


def test_scenario_cleanup_target_maps_only_private_targets(
    scheduler_modules: tuple[types.ModuleType, types.ModuleType],
) -> None:
    """A target with no matching destroy target must be rejected."""
    _, processes = scheduler_modules

    assert (
        processes.scenario_cleanup_target("molecule-scenario-goose-rocky10")
        == "molecule-cleanup-goose-rocky10"
    ), "a scenario target must map onto its own destroy target"
    for invalid in (
        "molecule-cleanup-goose-rocky10",
        "goose",
        "molecule-scenario",
        # A target that merely contains the scenario prefix must not be mapped
        # onto a cleanup target that no Makefile target answers to.
        "prefix-molecule-scenario-example",
    ):
        with pytest.raises(ValueError, match="not a private scenario target"):
            processes.scenario_cleanup_target(invalid)


def test_scenario_suffix_keeps_lossy_identities_distinct(
    scheduler_modules: tuple[types.ModuleType, types.ModuleType],
) -> None:
    """Sanitising or truncating an identity must not merge two distinct runs."""
    runner, _ = scheduler_modules

    colliding_pairs = (
        ("agent/one", "agent-one"),
        ("agent one", "agent-one"),
        ("///", "run"),
        ("-agent-", "agent"),
        (f"{TRUNCATED_IDENTITY}/one", f"{TRUNCATED_IDENTITY}-one"),
    )
    for first, second in colliding_pairs:
        assert runner.scenario_suffix(first, 0) != runner.scenario_suffix(second, 0), (
            f"{first!r} and {second!r} must not collapse onto one suffix"
        )

    digested = runner.scenario_suffix("agent/one", 0)
    assert len(digested) <= 40, "a digested suffix must stay within the cap"
    assert digested.replace("-", "").isalnum(), (
        "a digested suffix must stay container-safe"
    )


def test_bounded_identifiers_keep_lossy_identities_distinct() -> None:
    """Two targets that sanitise alike must still get their own log name.

    The scheduler names each scenario's retained log with this identifier, so a
    collision here would let two workers truncate or interleave each other's
    evidence.
    """
    colliding_pairs = (
        ("molecule-scenario-a/b", "molecule-scenario-a-b"),
        ("molecule-scenario-a b", "molecule-scenario-a-b"),
        ("molecule-scenario-a/", "molecule-scenario-a"),
        ("-molecule-scenario-a", "molecule-scenario-a"),
    )
    for first, second in colliding_pairs:
        first_name = bounded_identifier(first)
        second_name = bounded_identifier(second)

        assert first_name != second_name, (
            f"{first!r} and {second!r} must not share one retained log"
        )
        assert first_name.replace("-", "").isalnum(), (
            "a digested log name must stay path-safe"
        )


def test_production_adapters_spell_the_command_for_the_makefile() -> None:
    """Only the adapters may name Make's arguments and environment variables."""
    adapters = importlib.import_module("molecule_scenario_adapters")
    policy = importlib.import_module("molecule_scenario_policy")
    config = policy.RunnerConfig(
        jobs=1,
        run_suffix="test-run-123",
        make="make",
        targets=("molecule-scenario-packages-rocky10",),
    )
    command = policy.scenario_command(config, config.targets[0], 0)

    assert adapters.scenario_argv(command) == (
        "make",
        "--no-print-directory",
        f"MOLECULE_INSTANCE_SUFFIX={command.suffix}",
        "MOLECULE_SCHEDULER_OWNS_CLEANUP=1",
        "molecule-scenario-packages-rocky10",
    ), (
        "the adapter must pass the derived identity and ownership marker on the "
        "child command line, where they outrank inherited MAKEFLAGS"
    )

    environment = adapters.OsEnvironment.scenario_environment(command)
    assert environment["MOLECULE_INSTANCE_SUFFIX"] == command.suffix, (
        "the adapter must export the instance identity the Makefile reads"
    )
    assert environment["MOLECULE_SCHEDULER_OWNS_CLEANUP"] == "1", (
        "the adapter must mark the run as owning the scenario's cleanup"
    )


@pytest.mark.parametrize(
    ("suffix", "diagnostic"),
    [
        pytest.param("two words", r"outside \[A-Za-z0-9_.-\]", id="whitespace"),
        pytest.param("semi;colon", r"outside \[A-Za-z0-9_.-\]", id="command-separator"),
        pytest.param("dollar$sign", r"outside \[A-Za-z0-9_.-\]", id="dollar-sign"),
        pytest.param("", r"outside \[A-Za-z0-9_.-\]", id="empty"),
        pytest.param(".", r"single path component", id="current-directory"),
        pytest.param("..", r"single path component", id="parent-directory"),
    ],
)
def test_adapters_refuse_a_suffix_make_cannot_carry(
    suffix: str, diagnostic: str
) -> None:
    """A hand-built command must not smuggle an unsafe value into Make.

    The alphabet rule covers most refusals, but permitted characters are not
    enough on their own: a bare ``.`` or ``..`` uses only permitted characters
    yet would leave the retained-log root, so a second rule refuses it with its
    own message.
    """
    adapters = importlib.import_module("molecule_scenario_adapters")
    policy = importlib.import_module("molecule_scenario_policy")
    command = policy.ScenarioCommand(
        program="make",
        target="molecule-scenario-packages-rocky10",
        suffix=suffix,
    )

    with pytest.raises(ValueError, match=diagnostic):
        adapters.scenario_argv(command)


def test_molecule_state_is_isolated_and_reused_for_owned_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Separate runs must not share inventory or destroy another run's state."""
    adapters = importlib.import_module("molecule_scenario_adapters")
    policy = importlib.import_module("molecule_scenario_policy")
    monkeypatch.setattr(adapters.Path, "home", lambda: tmp_path)
    monkeypatch.setenv(MOLECULE_STATE_VARIABLE, str(tmp_path / "foreign-state"))
    states = []
    for run_suffix in ("first-run", "second-run"):
        config = policy.RunnerConfig(
            jobs=1,
            run_suffix=run_suffix,
            make="make",
            targets=("molecule-scenario-packages-rocky10",),
        )
        command = policy.scenario_command(config, config.targets[0], 0)
        state = Path(
            adapters.OsEnvironment.scenario_environment(command)[
                MOLECULE_STATE_VARIABLE
            ]
        )
        assert state == (
            tmp_path
            / ".ansible"
            / "tmp"
            / "dev-env-rocky-molecule-state"
            / command.suffix
        ), "the scheduler must override inherited state with its own instance path"
        assert adapters.OsEnvironment.scenario_environment(
            policy.scenario_command(
                config, policy.scenario_cleanup_target(command.target), 0
            )
        )[MOLECULE_STATE_VARIABLE] == str(state), (
            "explicit cleanup must address the state owned by that scenario"
        )
        states.append(state)
    assert len(set(states)) == len(states), (
        "independent runs must have separate inventories"
    )


def test_path_bearing_target_reaches_telemetry_only_as_a_bounded_label() -> None:
    """A handwritten target carrying a path must not leak that path."""
    simulation = Simulation(
        [PATH_BEARING_TARGET],
        [ScenarioSpec(duration=1, output_lines=2)],
        jobs=1,
    )

    status = simulation.run()

    assert status == 0, "a path-bearing target must be scheduled like any other"
    emitted = simulation.telemetry.events
    assert emitted, "the run must emit its own events"
    for event in emitted:
        record = event.render()
        assert "/" not in record, (
            f"an emitted telemetry record must not carry a path: {record}"
        )
        assert PATH_BEARING_TARGET not in record, (
            f"the raw target must never reach the telemetry stream: {record}"
        )
    labels = [event.scenario for event in emitted if event.scenario is not None]
    assert labels, "every scenario process must report an event of its own"
    for label in labels:
        assert len(label) <= MAX_IDENTIFIER_LENGTH, (
            "an emitted scenario label must stay within the identifier cap"
        )
