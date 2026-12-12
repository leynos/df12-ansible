"""Contract tests for the operational setup each lane depends on.

The placement, gate, cache and resource contracts alongside this one judge
relationships between the steps that remain. That leaves a class of change they
cannot see: deleting the rootless-Podman probe, inverting its assertion, dropping
a cache owner entirely, removing `runner.environment` from a key, or changing the
files a key hashes. Each of those is a plausible wrong implementation of this
migration, so each is pinned here.

See docs/developers-guide.md, "Continuous integration".
"""

from __future__ import annotations

import re
import typing as typ

import pytest
from ci_workflow_jobs import JobRecord, StepRecord, job_by_coordinate
from ci_workflow_reader import repository_documents
from ci_workflow_step_utils import case_id, step_named
from coderabbit_cli_test_utils import MAKEFILE

LINT_TEST_COORDINATE: typ.Final = ("lint-test.yml", "lint-test")
MOLECULE_COORDINATE: typ.Final = ("molecule.yml", "rocky10-podman")

# The rootless-Podman probe. The image is generated from GitHub's templates but
# is not identical to a GitHub-hosted image, and an hour is a long time to
# spend discovering the driver was unavailable.
PODMAN_PROBE_STEP: typ.Final = "Verify rootless Podman"
PODMAN_PROBE_LINES: typ.Final = (
    "podman --version",
    "rootless=\"$(podman info --format '{{.Host.Security.Rootless}}')\"",
    'test "$rootless" = "true"',
)
MOLECULE_GATE_STEP: typ.Final = "Run Molecule scenarios"

# The image-pull measurement. The command is pinned whole: a wrapped or
# neutered invocation leaves a step named for the measurement that measures
# nothing, and the figure it reports is what the decision on caching the store
# is taken from.
IMAGE_PULL_STEP: typ.Final = "Pull the scenario images"
IMAGE_PULL_COMMAND: typ.Final = (
    'uv run --no-project --python "${PYTHON_VERSION}" '
    '--with "pyyaml==${PYYAML_VERSION}" '
    "python scripts/ci_image_store.py pull "
    '--identity-output "${MOLECULE_LOG_DIRECTORY}/scenario-image-identities.json"'
)
# The parser's pin, declared once in the job's environment. Asserted by value:
# an unpinned requirement resolves to whatever the registry holds that hour.
PYYAML_VERSION: typ.Final = "6.0.3"

# Every cache owner each lane must declare, named by the step that owns it and
# the paths it claims. A contract that only compares surviving cache steps with
# one another is satisfied by deleting one outright.
CACHE_OWNERS: typ.Final = {
    LINT_TEST_COORDINATE: {
        "Restore Ansible tooling": (
            "~/.ansible/collections",
            "~/.cache/uv-ci",
            "~/.local/share/uv-ci-bin",
            "~/.local/share/uv-ci-tools",
        ),
        "Restore gate uv store": (".uv-cache",),
    },
    MOLECULE_COORDINATE: {
        "Restore Ansible tooling": (
            "~/.ansible/collections",
            "~/.cache/uv-ci",
            "~/.local/share/uv-ci-bin",
            "~/.local/share/uv-ci-tools",
        ),
        "Restore gate uv store": (".uv-cache",),
    },
}

# Components every cache key must carry. `runner.environment` reads
# `self-hosted` on a private runner and `github-hosted` on GitHub, which is
# exactly the isolation a compiled tool or a resolved environment needs between
# the two, and keeps a generation from crossing if a lane ever moves.
REQUIRED_KEY_COMPONENTS: typ.Final = (
    "${{ runner.os }}",
    "${{ runner.arch }}",
    "${{ runner.environment }}",
)

# The files whose contents each generation is keyed on. Dropping one lets a
# stale generation serve a changed pin.
REQUIRED_KEY_HASHES: typ.Final = {
    ("lint-test.yml", "Restore Ansible tooling"): ("ansible/requirements.yml",),
    ("lint-test.yml", "Restore gate uv store"): (
        "Makefile",
        "pyproject.toml",
    ),
    ("molecule.yml", "Restore Ansible tooling"): (
        "ansible/requirements.yml",
        "tools/molecule/pyproject.toml",
        "tools/molecule/uv.lock",
    ),
    ("molecule.yml", "Restore gate uv store"): (
        "Makefile",
        "ansible/requirements.yml",
        "tools/molecule/pyproject.toml",
        "tools/molecule/uv.lock",
        "tools/molecule-bdd/pyproject.toml",
        "tools/molecule-bdd/uv.lock",
    ),
}

# Toolchain setup the lint-test lane may not assume the image provides.
TOOLCHAIN_STEPS: typ.Final = {
    "Set up Python": ("actions/setup-python", "python-version", "PYTHON_VERSION"),
    "Set up Node.js": ("actions/setup-node", "node-version", "NODE_VERSION"),
}
PINNED_TOOLCHAIN_VERSIONS: typ.Final = {"PYTHON_VERSION": "3.12", "NODE_VERSION": "20"}


def _restore_steps(job: JobRecord) -> dict[str, StepRecord]:
    """Return the job's cache restore steps, keyed by step name."""
    return {
        step.name: step
        for step in job.steps
        if step.uses is not None and "actions/cache/restore@" in step.uses
        if step.name is not None
    }


def _declared_paths(step: StepRecord) -> tuple[str, ...]:
    """Return the paths a cache step claims, sorted for comparison."""
    value = step.with_values.get("path")
    assert isinstance(value, str), f"{step.name!r} must declare paths"
    return tuple(sorted(line.strip() for line in value.splitlines() if line.strip()))


def test_molecule_lane_proves_rootless_podman_before_the_scenarios() -> None:
    """The probe runs unconditionally, asserts rootless, and precedes the gate.

    Each line is pinned, not merely the step's presence: deleting the
    assertion, or inverting it to accept a rootful store, would otherwise leave
    a step named for the probe that proves nothing.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    probe = step_named(job, PODMAN_PROBE_STEP)
    assert not probe.has_condition, "the Podman probe must carry no condition"
    assert not probe.has_continue_on_error, (
        "the Podman probe must not discard its verdict"
    )
    lines = {line.strip() for line in (probe.run or "").splitlines()}
    missing = [line for line in PODMAN_PROBE_LINES if line not in lines]
    assert not missing, f"the Podman probe must run each of {missing}"
    assert probe.index < step_named(job, MOLECULE_GATE_STEP).index, (
        "the Podman probe must run before the scenarios it vouches for"
    )


def test_molecule_lane_pulls_the_scenario_images_before_the_scenarios() -> None:
    """The pull is measured on its own, between the probe and the gate.

    Both bounds are asserted. A pull placed before the rootless probe would
    report a figure from a store the scenarios cannot use, and one placed
    after the gate would measure a store the scenarios had already filled,
    which is a pull cost of nothing.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    step = step_named(job, IMAGE_PULL_STEP)
    assert (step.run or "").strip() == IMAGE_PULL_COMMAND, (
        f"the measurement must run exactly {IMAGE_PULL_COMMAND!r}, got {step.run!r}"
    )
    assert not step.has_condition, "the measurement must carry no condition"
    assert not step.has_continue_on_error, (
        "a measurement that discards its verdict reports a pull that failed "
        "as a pull that cost nothing"
    )
    assert step_named(job, PODMAN_PROBE_STEP).index < step.index, (
        "the pull must follow the probe that proves the store is usable"
    )
    assert step.index < step_named(job, MOLECULE_GATE_STEP).index, (
        "the pull must precede the scenarios whose cost it separates"
    )
    declared = typ.cast(
        "dict[str, dict[str, object]]", repository_documents()["molecule.yml"]["jobs"]
    )["rocky10-podman"].get("env")
    assert isinstance(declared, dict), "the Molecule job must declare an environment"
    assert declared.get("PYYAML_VERSION") == PYYAML_VERSION, (
        "the parser's pin is what makes the measurement reproducible, so it is "
        f"asserted by value; expected {PYYAML_VERSION}, got "
        f"{declared.get('PYYAML_VERSION')!r}"
    )


def test_fingerprint_uses_the_image_pull_yaml_pin() -> None:
    """Both image readers use the same pinned YAML parser release."""
    makefile = MAKEFILE.read_text(encoding="utf-8")
    pin = re.search(r"(?m)^PYYAML_VERSION \?= (\S+)$", makefile)

    assert pin is not None, "the Makefile must provide a local PyYAML pin"
    assert pin.group(1) == PYYAML_VERSION, (
        "the fingerprint default and CI image-pull pin must agree"
    )
    assert '--with "pyyaml==$(PYYAML_VERSION)"' in makefile, (
        "the fingerprint must load PyYAML from that pinned requirement"
    )


@pytest.mark.parametrize("coordinate", sorted(CACHE_OWNERS), ids=case_id)
def test_lane_declares_exactly_its_reviewed_cache_owners(
    coordinate: tuple[str, str],
) -> None:
    """Each lane's restore steps and their paths are pinned by name.

    Compared both ways: an unlisted owner fails as loudly as a deleted one, so
    a new cache cannot appear without review.
    """
    job = job_by_coordinate(*coordinate, repository_documents())
    observed = {
        name: _declared_paths(step) for name, step in _restore_steps(job).items()
    }
    expected = {
        name: tuple(sorted(paths)) for name, paths in CACHE_OWNERS[coordinate].items()
    }
    assert observed == expected, (
        f"{job.workflow}:{job.job_id} cache owners drifted; expected {expected}, "
        f"got {observed}"
    )


@pytest.mark.parametrize("coordinate", sorted(CACHE_OWNERS), ids=case_id)
def test_every_cache_key_isolates_the_runner_estate(
    coordinate: tuple[str, str],
) -> None:
    """Every key names the operating system, architecture and environment.

    Without `runner.environment` an archive built on one estate can be
    restored on the other, which is how a compiled tool ends up linked against
    the wrong C library.
    """
    job = job_by_coordinate(*coordinate, repository_documents())
    for name, step in _restore_steps(job).items():
        key = step.with_values.get("key")
        assert isinstance(key, str), f"{name!r} must declare a key"
        missing = [part for part in REQUIRED_KEY_COMPONENTS if part not in key]
        assert not missing, f"{job.workflow} {name!r} key must carry {missing}"


@pytest.mark.parametrize(
    ("coordinate", "hashed"), sorted(REQUIRED_KEY_HASHES.items()), ids=case_id
)
def test_cache_key_hashes_the_files_that_decide_its_contents(
    coordinate: tuple[str, str], hashed: tuple[str, ...]
) -> None:
    """Each generation is keyed on every file that pins what it holds."""
    workflow_name, step_name = coordinate
    job_id = "lint-test" if workflow_name == "lint-test.yml" else "rocky10-podman"
    step = step_named(
        job_by_coordinate(workflow_name, job_id, repository_documents()), step_name
    )
    key = step.with_values.get("key")
    assert isinstance(key, str), f"{step_name!r} must declare a key"
    # Parsed rather than searched, for the reason `_hashed_files` gives: a path
    # elsewhere in the key text would satisfy a substring reading while the
    # generated key stayed blind to the file.
    missing = [name for name in hashed if name not in _hashed_files(key)]
    assert not missing, f"{workflow_name} {step_name!r} key must hash {missing}"


def _hashed_files(key: str) -> set[str]:
    """Return the paths a ``hashFiles`` call in *key* names.

    Parsed rather than searched: a key that mentioned a path in a comment or in
    the step's own text would satisfy a substring reading while the generated
    key stayed blind to the file.

    Returns
    -------
    set[str]
        The quoted paths inside every ``hashFiles(...)`` in the key.
    """
    return {
        path
        for call in re.finditer(r"hashFiles\((?P<paths>[^)]*)\)", key, flags=re.DOTALL)
        for path in re.findall(r"'(?P<path>[^']+)'", call.group("paths"))
    }


def test_molecule_cache_keys_cover_every_project_the_gate_materializes() -> None:
    """Every project the Makefile resolves appears in the gate store's key.

    The project list is derived from the Makefile rather than restated, which
    is the point: adding a toolchain project is exactly the change that would
    otherwise leave a cache generation keyed on projects the environment no
    longer matches.
    """
    makefile_text = MAKEFILE.read_text(encoding="utf-8")
    projects = set(re.findall(r"MOLECULE_\w*PROJECT \?= (\S+)", makefile_text))
    assert projects, (
        "the Makefile must name its toolchain projects through overridable "
        "variables for this contract to derive anything"
    )

    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    key = step_named(job, "Restore gate uv store").with_values.get("key")
    assert isinstance(key, str), "the gate uv store must declare a key"
    hashed = _hashed_files(key)

    for project in sorted(projects):
        for manifest in ("pyproject.toml", "uv.lock"):
            expected = f"{project}/{manifest}"
            assert expected in hashed, (
                f"the gate uv store key must hash {expected!r}; a generation "
                "keyed without it does not describe the resolution the store holds"
            )


@pytest.mark.parametrize(
    "step_name", ["Restore Ansible tooling", "Save Ansible tooling"]
)
def test_molecule_tooling_key_names_the_image_pull_pin(step_name: str) -> None:
    """The owner of the CI uv store keys on the parser the image pull installs.

    The image-pull step resolves ``pyyaml==${PYYAML_VERSION}`` into that store,
    and no hashed file names the version. Without it in the key, a changed pin
    still restores the old generation as an exact hit, and the save step skips
    an exact-hit key, so the store holding the new parser is never kept.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    key = step_named(job, step_name).with_values.get("key")
    assert isinstance(key, str), f"{step_name!r} must declare a key"
    assert "${{ env.PYYAML_VERSION }}" in key, (
        f"{step_name!r} key must name the image-pull pin, PYYAML_VERSION; got {key!r}"
    )


@pytest.mark.parametrize(
    ("step_name", "expected"), sorted(TOOLCHAIN_STEPS.items()), ids=case_id
)
def test_lint_test_lane_installs_its_toolchain_explicitly(
    step_name: str, expected: tuple[str, str, str]
) -> None:
    """Python and Node are installed by a pinned action at a pinned version.

    A runner image carries its own interpreters, which move with the image, so
    the lane names what it needs rather than inheriting whatever the image
    shipped.
    """
    action, input_name, variable = expected
    job = job_by_coordinate(*LINT_TEST_COORDINATE, repository_documents())
    step = step_named(job, step_name)
    assert step.uses is not None and step.uses.startswith(f"{action}@"), (
        f"{step_name!r} must use {action}, got {step.uses!r}"
    )
    requested = step.with_values.get(input_name)
    assert requested == "${{ env." + variable + " }}", (
        f"{step_name!r} must request {input_name} through env.{variable}, got "
        f"{requested!r}"
    )


@pytest.mark.parametrize(
    ("variable", "version"), sorted(PINNED_TOOLCHAIN_VERSIONS.items()), ids=case_id
)
def test_toolchain_variables_resolve_to_an_exact_version(
    variable: str, version: str
) -> None:
    """The variables those steps read name an exact version, not a moving one.

    Asserting the reference alone checks nothing: a variable set to `latest`,
    or a misspelt variable name, satisfies a token-only match.
    """
    jobs = typ.cast(
        "dict[str, dict[str, object]]", repository_documents()["lint-test.yml"]["jobs"]
    )
    environment = typ.cast("dict[str, object]", jobs["lint-test"]["env"])
    assert environment.get(variable) == version, (
        f"lint-test must pin {variable} to {version!r}, got "
        f"{environment.get(variable)!r}"
    )
