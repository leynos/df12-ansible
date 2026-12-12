"""Behaviour tests for repeated infrastructure fixture preparation.

`make molecule` runs each infra_tools scenario through its complete Molecule
sequence with `--destroy=never`, then runs this module against the container it
retained. The assertions here cover what the destroy/create/prepare cycle
cannot: an explicit `molecule prepare --force` on an already-converged
instance, and a preparation after a fixture version changes.

The instance is addressed by container name. When the scenario or instance
variables are unset the scenarios skip, so the Podman-free `make test` gate
stays green; when they are set but the container is not running the scenarios
fail rather than skip, so the Molecule gate cannot pass by silently skipping.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from infra_tools_retained_expectations import (
    DUPLICATE_MEMBER_ARCHIVES,
    MALFORMED_ARCHIVES,
    assert_changed_archive_phase,
    assert_changed_member_served,
    assert_installed_matches_archive,
    assert_no_plan,
    assert_outdated_seed,
    assert_spaced_root_unchanged,
    assert_unchanged_phase,
)
from infra_tools_retained_fixture import Experiment
from infra_tools_retained_guards import confirm_guard_inputs, role_defaults
from infra_tools_retained_instance import RetainedInstance
from infra_tools_retained_molecule import MoleculeRunner
from infra_tools_retained_state import (
    ARCHIVES,
    INSTANCE_ENV,
    SCENARIO_ENV,
    SENTINEL_PATH,
    SPACED_FIXTURE_ROOT,
    STATE_ENV,
    SUFFIX_ENV,
    TOOL_NAMES,
)

ROCKY10 = "rocky10"
ROCKY10_UPDATE = "rocky10-update"
# A version the fixture cannot already be serving. `0.1.0` belongs to the
# update scenario's deliberate outdated seed, so it is excluded as well.
CHANGED_TFLINT_VERSION = "9.9.9"
CHANGED_CONFTEST_VERSION = "9.9.9"
# The container-name prefix each scenario's molecule.yml declares. The fixture
# checks the binding before it touches the container, so a wiring mistake can
# never mutate another scenario's instance.
PLATFORM_PREFIXES = {
    ROCKY10: "infra-tools-rocky10-",
    ROCKY10_UPDATE: "infra-update-",
}


def _expected_instance_name() -> str:
    """Return the container name the scenario must have retained.

    Returns
    -------
    str
        The suffixed container name derived from the scenario and suffix.
    """
    scenario = os.environ[SCENARIO_ENV]
    prefix = PLATFORM_PREFIXES.get(scenario)
    assert prefix is not None, f"unknown retained scenario {scenario!r}"
    suffix = os.environ.get(SUFFIX_ENV)
    assert suffix, "the Make target must forward MOLECULE_INSTANCE_SUFFIX"
    name = os.environ[INSTANCE_ENV]
    assert name == f"{prefix}{suffix}", (
        f"the retained instance must be {prefix}{suffix}, not {name}"
    )
    return name


@pytest.fixture(scope="session")
def instance() -> RetainedInstance:
    """Return the Molecule-retained container under test."""
    if not os.environ.get(SCENARIO_ENV) or not os.environ.get(INSTANCE_ENV):
        pytest.skip(
            f"set {SCENARIO_ENV} and INFRA_TOOLS_MOLECULE_INSTANCE to a retained "
            "Molecule instance to run the repeated-preparation scenarios "
            "(see `make molecule`)"
        )
    # Reject a mismatched scenario, suffix and name before anything touches
    # the container, so a wiring mistake cannot mutate another instance.
    name = _expected_instance_name()
    runtime = os.environ.get("CONTAINER_DRIVER") or "podman"
    resolved = shutil.which(runtime)
    assert resolved is not None, f"{runtime} is required to reach {name}"
    retained = RetainedInstance(resolved, name)
    retained.confirm_running()
    if not retained.exists(SENTINEL_PATH):
        retained.create_sentinel()
    return retained


@pytest.fixture(scope="session")
def experiment(
    instance: RetainedInstance, tmp_path_factory: pytest.TempPathFactory
) -> Experiment:
    """Return an experiment bound to the retained instance and its scenario."""
    runner = MoleculeRunner.from_environment()
    return Experiment(
        instance=instance,
        runner=runner,
        directory=tmp_path_factory.mktemp("retained-prepare"),
        defaults=role_defaults(runner.role_directory),
    )


def _require_scenario(experiment: Experiment, *allowed: str) -> None:
    """Skip unless the retained instance belongs to one of *allowed*."""
    if experiment.runner.scenario not in allowed:
        pytest.skip(
            f"this scenario applies to the {'/'.join(allowed)} retained instance, "
            f"not {experiment.runner.scenario}"
        )


def test_repeated_preparation_preserves_the_settled_fixture(
    experiment: Experiment,
) -> None:
    """An unchanged forced preparation must keep the converged fixture settled."""
    _require_scenario(experiment, ROCKY10)
    confirm_guard_inputs(experiment.instance, experiment.defaults)

    phase = experiment.unchanged_phase(name=f"{ROCKY10}-unchanged")
    assert_unchanged_phase(phase)
    assert_no_plan(experiment.check(phase.config), experiment.instance.name)


def _require_corrupt_archives_rebuilt(
    experiment: Experiment, *, name: str, script: str, description: str
) -> None:
    """Build *script*'s archives, force preparation, and require both rebuilt."""
    built = experiment.instance.run("python3", "-c", script)
    assert built.returncode == 0, (
        f"the {description} archives must be constructible: {built.stderr.strip()}"
    )
    corrupt = experiment.instance.observe()
    for archive in ARCHIVES:
        source_sha256 = experiment.instance.sha256(archive.source_path)
        assert corrupt.member_sha256[archive.name] == source_sha256, (
            f"the {description} {archive.name} must still hash like its source, "
            "so the byte comparison alone would accept it"
        )

    config = experiment.base_config(name)
    experiment.prepare(config)

    after = experiment.instance.observe()
    for archive in ARCHIVES:
        assert after.archives[archive.name] != corrupt.archives[archive.name], (
            f"the {description} {archive.name} must be rebuilt"
        )
        assert after.member_sha256[archive.name] == experiment.instance.sha256(
            archive.source_path
        ), f"the rebuilt {archive.name} must serve its source"
        assert not experiment.instance.exists(archive.staging_path), (
            f"a rebuild must not leave {archive.staging} behind"
        )
    assert_no_plan(experiment.check(config), experiment.instance.name)


def test_malformed_archive_structure_is_rebuilt_from_its_source(
    experiment: Experiment,
) -> None:
    """A member that hashes correctly but is unusable must still be rebuilt."""
    _require_scenario(experiment, ROCKY10)
    confirm_guard_inputs(experiment.instance, experiment.defaults)
    _require_corrupt_archives_rebuilt(
        experiment,
        name="malformed-archives",
        script=MALFORMED_ARCHIVES,
        description="malformed",
    )


def test_duplicate_root_member_is_rebuilt_from_its_source(
    experiment: Experiment,
) -> None:
    """A second member entry must not hide behind a correct combined hash."""
    _require_scenario(experiment, ROCKY10)
    confirm_guard_inputs(experiment.instance, experiment.defaults)
    _require_corrupt_archives_rebuilt(
        experiment,
        name="duplicate-members",
        script=DUPLICATE_MEMBER_ARCHIVES,
        description="duplicate-member",
    )


def test_update_preparation_restores_the_outdated_seed(
    experiment: Experiment,
) -> None:
    """The update scenario's forced preparation must restore its 0.1.0 seed."""
    _require_scenario(experiment, ROCKY10_UPDATE)
    confirm_guard_inputs(experiment.instance, experiment.defaults)

    phase = experiment.unchanged_phase(name=f"{ROCKY10_UPDATE}-unchanged")
    assert_outdated_seed(phase)
    assert phase.after.archives == phase.before.archives, (
        "an unchanged update preparation must not rebuild either archive: "
        f"{phase.before.archives} -> {phase.after.archives}"
    )
    assert phase.after.archive_identity == phase.before.archive_identity, (
        "an unchanged update preparation must not replace either archive, "
        "even identically: "
        f"{phase.before.archive_identity} -> {phase.after.archive_identity}"
    )

    sequence = experiment.run_sequence(phase.config)
    assert_installed_matches_archive(sequence)
    assert_no_plan(experiment.check(phase.config), experiment.instance.name)


def test_spaced_fixture_root_keeps_an_unchanged_preparation_settled(
    experiment: Experiment,
) -> None:
    """A root containing spaces must not make an unchanged preparation rebuild."""
    _require_scenario(experiment, ROCKY10)
    confirm_guard_inputs(experiment.instance, experiment.defaults)

    phase = experiment.spaced_root_phase(
        name="spaced-root",
        root=SPACED_FIXTURE_ROOT,
    )
    assert_spaced_root_unchanged(phase, SPACED_FIXTURE_ROOT)


def test_changed_tflint_version_rebuilds_only_the_tflint_archive(
    experiment: Experiment,
) -> None:
    """A TFLint version change must rebuild `tflint.zip` and reset the pair."""
    _require_scenario(experiment, ROCKY10)
    confirm_guard_inputs(experiment.instance, experiment.defaults)

    phase = experiment.changed_version_phase(
        name="tflint-version",
        variable="infra_tools_tflint_version",
        value=CHANGED_TFLINT_VERSION,
        archive="tflint.zip",
    )
    assert_changed_archive_phase(phase)
    assert phase.after.marker == "absent", (
        "a fixture pair that no longer matches must record the absent state, "
        f"got {phase.after.marker!r}"
    )
    for name in TOOL_NAMES:
        assert not phase.after.tools[name].exists, (
            f"the mismatched {name} executable must be removed, not left stale"
        )
    assert_changed_member_served(
        phase, "tflint", f"TFLint version {CHANGED_TFLINT_VERSION}"
    )

    sequence = experiment.run_sequence(phase.config)
    assert_installed_matches_archive(sequence)
    assert sequence.settled.tools["tflint"].output == (
        f"TFLint version {CHANGED_TFLINT_VERSION}"
    ), "the converged TFLint must report the changed fixture version"
    assert_no_plan(experiment.check(phase.config), experiment.instance.name)


def test_changed_conftest_version_rebuilds_only_the_conftest_archive(
    experiment: Experiment,
) -> None:
    """A Conftest version change must rebuild `conftest.tar.gz` alone."""
    _require_scenario(experiment, ROCKY10_UPDATE)
    confirm_guard_inputs(experiment.instance, experiment.defaults)

    phase = experiment.changed_version_phase(
        name="conftest-version",
        variable="infra_tools_conftest_version",
        value=CHANGED_CONFTEST_VERSION,
        archive="conftest.tar.gz",
    )
    assert_changed_archive_phase(phase)
    assert_outdated_seed(phase)
    assert_changed_member_served(
        phase, "conftest", f"Conftest: {CHANGED_CONFTEST_VERSION}"
    )

    sequence = experiment.run_sequence(phase.config)
    assert_installed_matches_archive(sequence)
    assert sequence.settled.tools["conftest"].output == (
        f"Conftest: {CHANGED_CONFTEST_VERSION}"
    ), "the converged Conftest must report the changed fixture version"
    assert_no_plan(experiment.check(phase.config), experiment.instance.name)


def test_corrupt_archive_is_rebuilt_without_a_staging_remainder(
    experiment: Experiment,
) -> None:
    """A corrupt published archive must be rebuilt from its source."""
    _require_scenario(experiment, ROCKY10)
    confirm_guard_inputs(experiment.instance, experiment.defaults)

    archive = ARCHIVES[0]
    before = experiment.instance.observe()
    experiment.instance.write_text(archive.path, "not an archive\n")
    corrupt = experiment.instance.sha256(archive.path)
    assert corrupt != before.archives[archive.name], "the archive must now be corrupt"

    config = experiment.base_config("corrupt-archive")
    experiment.prepare(config)

    after = experiment.instance.observe()
    # The scenario's fixture source is whatever the preceding phase left
    # behind; the archive must serve exactly that, not the bytes it held before
    # the corruption.
    source_text = experiment.instance.read_text(archive.source_path)
    source_sha256 = experiment.instance.sha256(archive.source_path)
    assert after.members[archive.name] == source_text, (
        "the rebuilt archive must serve its current fixture source's bytes"
    )
    assert after.member_sha256[archive.name] == source_sha256, (
        "the rebuilt archive's member must be the fixture source's exact bytes"
    )
    assert after.archives[archive.name] != corrupt, (
        "the corrupt bytes must not remain published"
    )
    for candidate in ARCHIVES:
        assert not experiment.instance.exists(candidate.staging_path), (
            f"a rebuild must not leave {candidate.staging} behind"
        )
    # The fixture source is what the rebuilt archive now serves, so proving it
    # still runs proves the archive's member is a working executable.
    source = experiment.instance.run(archive.source_path, "--version")
    assert source.returncode == 0, (
        f"the rebuilt archive's {archive.member} source must still run: "
        f"{source.stderr.strip()}"
    )
    assert source.stdout.strip(), (
        f"the rebuilt archive's {archive.member} source must report a version"
    )


def test_retained_instance_environment_matches_the_scenario(
    experiment: Experiment,
) -> None:
    """The experiment must address the retained scenario's own container."""
    _require_scenario(experiment, ROCKY10, ROCKY10_UPDATE)
    assert experiment.instance.name == _expected_instance_name(), (
        "the experiment must observe the container the scenario retained"
    )
    # The scheduler supplies the private state directory; a direct focused run
    # leaves it unset, and Molecule's default directory is then the one both
    # the scenario and the experiment already used.
    state = os.environ.get(STATE_ENV)
    if state is not None:
        assert state, "a supplied MOLECULE_EPHEMERAL_DIRECTORY must not be empty"
        assert Path(state).is_dir(), "the retained scenario's state must exist"
    assert experiment.runner.role_directory.name == "infra_tools", (
        "the experiment must run from the role directory it tests"
    )
