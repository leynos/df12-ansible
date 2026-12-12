"""Behavioural tests for the rust_crates Weave install diagnostic.

The static contract tests in `test_rust_crates_role.py` read the role's YAML
and check its shape. They cannot prove what an operator actually sees, because
the reported outcome depends on Ansible evaluating the `regex` test and the
`ternary` filter against real `cargo install --list` output.

These tests lift the real "Report Weave crate install decision" task out of the
role's task files and run it through Ansible against controlled Cargo
provenance and executable-probe results, so a reversed ternary or a lost
verbosity gate fails here rather than in production. Only that one task runs;
the surrounding role installs toolchains and is far too costly to exercise for
a diagnostic.

Run with `pytest -q tests/test_rust_crates_role_behaviour.py`.
"""

import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from test_yaml_task_utils import YamlTask, find_yaml_task, load_yaml_tasks
from weave_pin import WEAVE_PIN

REPO_ROOT = Path(__file__).resolve().parents[1]
RUST_CRATES_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/rust_crates/tasks/main.yml"
)
WEAVE_TASKS = RUST_CRATES_TASKS.with_name("weave.yml")
DECISION_TASK_NAME = "Report Weave crate install decision"
WEAVE_CRATES = ("weave-cli", "weave-driver")

INSTALL_OUTCOME = "install tagged Git source"
KEEP_OUTCOME = "keep installed tagged Git source"

_PINNED_SOURCE = (
    f"https://github.com/Ataraxy-Labs/weave.git?tag=v{WEAVE_PIN}#0123456789abcdef"
)
_REGISTRY_SOURCE = "registry+https://github.com/rust-lang/crates.io-index"
# `cargo install --list` output showing both crates already installed from the
# pinned tagged Git source, which is what the role's guard regex looks for.
MATCHING_CARGO_OUTPUT = "".join(
    f"{crate} v{WEAVE_PIN} ({_PINNED_SOURCE}):\n    {crate}\n" for crate in WEAVE_CRATES
)
# The same crates installed from crates.io instead of the pinned tag.
MISMATCHED_CARGO_OUTPUT = "".join(
    f"{crate} v{WEAVE_PIN} ({_REGISTRY_SOURCE}):\n    {crate}\n"
    for crate in WEAVE_CRATES
)


def _version_probes(weave: str, driver: str) -> list[dict[str, object]]:
    """Return recorded `--version` probe results for both Weave executables.

    The `weave-cli` package installs the `weave` executable, so the two
    packages are probed under different binary names.
    """
    return [
        {"item": "weave-cli", "rc": 0, "stdout": f"weave {weave}\n"},
        {"item": "weave-driver", "rc": 0, "stdout": f"weave-driver {driver}\n"},
    ]


# The executables match the tagged source the Cargo metadata records.
HEALTHY_VERSION_PROBES = _version_probes(WEAVE_PIN, WEAVE_PIN)
# Cargo metadata can keep reporting the pinned source after the executable is
# replaced, so a stale binary must force the reinstall on its own.
STALE_VERSION_PROBES = _version_probes("0.2.6", "0.2.6")


def _role_tasks() -> list[YamlTask]:
    """Return the role's tasks, matching the static contract tests' search."""
    return load_yaml_tasks(RUST_CRATES_TASKS) + load_yaml_tasks(WEAVE_TASKS)


def _decision_playbook(
    cargo_output: str, version_probes: list[dict[str, object]]
) -> list[dict[str, object]]:
    """Return a play wrapping the role's real decision task verbatim."""
    decision_task = find_yaml_task(_role_tasks(), DECISION_TASK_NAME)

    return [
        {
            "name": "Weave install decision diagnostic",
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars": {
                "rust_crates_weave_installed_packages": {"stdout": cargo_output},
                "rust_crates_weave_versions": {"results": version_probes},
                "rust_crates_weave_version": WEAVE_PIN,
            },
            "tasks": [decision_task],
        }
    ]


def _run_decision(
    tmp_path: Path,
    cargo_output: str,
    version_probes: list[dict[str, object]],
    *,
    verbose: bool,
) -> str:
    """Run the decision task through Ansible and return its stdout."""
    playbook = tmp_path / "weave_decision.yml"
    playbook.write_text(
        yaml.safe_dump(
            _decision_playbook(cargo_output, version_probes), sort_keys=False
        ),
        encoding="utf-8",
    )
    argv = [
        sys.executable,
        "-m",
        "ansible.cli.playbook",
        "-i",
        "localhost,",
        "-c",
        "local",
        str(playbook),
    ]
    if verbose:
        argv.append("-v")

    try:
        result = subprocess.run(
            argv,
            check=False,
            text=True,
            capture_output=True,
            timeout=180,
            env={
                "PATH": "/usr/bin:/bin",
                "HOME": str(tmp_path),
                "ANSIBLE_NOCOLOR": "1",
            },
        )
    except subprocess.TimeoutExpired as exc:  # pragma: no cover - defensive
        message = "Ansible did not evaluate the Weave decision within 180 seconds"
        raise AssertionError(message) from exc

    assert result.returncode == 0, (
        f"Weave decision playbook failed:\n{result.stdout}\n{result.stderr}"
    )
    return result.stdout


@pytest.mark.parametrize(
    ("cargo_output", "version_probes", "expected_outcome"),
    [
        pytest.param(
            MISMATCHED_CARGO_OUTPUT,
            HEALTHY_VERSION_PROBES,
            INSTALL_OUTCOME,
            id="unpinned-source-installs",
        ),
        pytest.param(
            MATCHING_CARGO_OUTPUT,
            HEALTHY_VERSION_PROBES,
            KEEP_OUTCOME,
            id="pinned-source-kept",
        ),
        pytest.param(
            MATCHING_CARGO_OUTPUT,
            STALE_VERSION_PROBES,
            INSTALL_OUTCOME,
            id="stale-executable-installs",
        ),
    ],
)
def test_weave_decision_reports_the_outcome_matching_install_state(
    tmp_path: Path,
    cargo_output: str,
    version_probes: list[dict[str, object]],
    expected_outcome: str,
) -> None:
    """Each crate reports the outcome implied by its source and executable."""
    rejected_outcome = (
        KEEP_OUTCOME if expected_outcome == INSTALL_OUTCOME else INSTALL_OUTCOME
    )
    stdout = _run_decision(tmp_path, cargo_output, version_probes, verbose=True)

    for crate in WEAVE_CRATES:
        assert f"Weave crate {crate} decision: {expected_outcome}" in stdout, (
            f"{crate} must report {expected_outcome!r} for this install state"
        )
        assert f"Weave crate {crate} decision: {rejected_outcome}" not in stdout, (
            f"{crate} must not report {rejected_outcome!r} for this install state"
        )


def test_weave_decision_is_silent_without_verbose_output(tmp_path: Path) -> None:
    """The diagnostic stays opt-in, emitting nothing at default verbosity."""
    stdout = _run_decision(
        tmp_path, MISMATCHED_CARGO_OUTPUT, HEALTHY_VERSION_PROBES, verbose=False
    )

    assert INSTALL_OUTCOME not in stdout, (
        "the decision diagnostic must not appear at default verbosity"
    )
    assert KEEP_OUTCOME not in stdout, (
        "the decision diagnostic must not appear at default verbosity"
    )
