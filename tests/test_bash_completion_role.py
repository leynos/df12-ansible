"""Regression tests for the bash_completion Ansible role.

The Rocky 10 repositories ship bash-completion 2.11, which predates the
``_comp_`` API and the on-demand loader current completion scripts expect, so
the role installs a pinned RPM from the ``leynos/bash-completions-rpm`` release
pipeline instead. These tests parse the role's defaults, task YAML, and Molecule
scenario structurally to assert that the install path stays pinned, installed
through DNF, and correctly gated under check mode. The download's own
contracts — the pinned asset URL, the committed checksum, and the bounded
request timeout with retries — are asserted in
``test_bash_completion_download_policy.py``.

The check-mode assertions matter because ``get_url`` never writes its
destination under ``--check``: without the guards, the DNF step would have no
file to install and the closing verification would assert against state check
mode has not changed. The Molecule scenario's ``check`` step covers the same
branch against a live host, but only through the separate Podman gate.
"""

import typing as typ
from pathlib import Path

import pytest
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
BASH_COMPLETION_ROLE = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/bash_completion"
)
BASH_COMPLETION_DEFAULTS = BASH_COMPLETION_ROLE / "defaults/main.yml"
BASH_COMPLETION_TASKS = BASH_COMPLETION_ROLE / "tasks/main.yml"
BASH_COMPLETION_MOLECULE = BASH_COMPLETION_ROLE / "molecule/rocky10"
MAKEFILE = REPO_ROOT / "Makefile"

# The staging path the role downloads to, asserted as a literal string rather
# than used as a filesystem path here; see tests/test_molecule_parallel.py for
# the same exemption. The role's use of /tmp matches shellcheck and
# rust_crates.
DOWNLOAD_DEST = "/".join(("", "tmp", "{{ bash_completion_rpm_file }}"))

INSTALL_BLOCK = "Install the pinned bash-completion release"
DNF_TASK = "Install the bash-completion RPM via DNF"
QUERY_TASK = "Query the installed bash-completion version"
NEEDS_INSTALL_TASK = "Determine whether the pinned RPM needs installing"
CHECK_MODE_REPORT_TASK = "Report the install that check mode would perform"
VERIFY_TASK = "Verify the installed bash-completion EVR"
ASSERT_TASK = "Assert bash-completion reports the pinned EVR"

# The install block runs only when the pinned EVR is missing and this is a real
# run; the verification pair is skipped only when check mode left the install
# pending, so a converged host still verifies under --check.
INSTALL_WHEN = "bash_completion_needs_install and not ansible_check_mode"
CHECK_MODE_REPORT_WHEN = "bash_completion_needs_install and ansible_check_mode"
VERIFY_WHEN = "not (ansible_check_mode and bash_completion_needs_install)"


@pytest.fixture(scope="module")
def defaults() -> dict[str, object]:
    """Return the parsed role defaults."""
    return load_yaml_mapping(BASH_COMPLETION_DEFAULTS)


@pytest.fixture(scope="module")
def tasks() -> list[YamlTask]:
    """Return the parsed role task list."""
    return load_yaml_tasks(BASH_COMPLETION_TASKS)


def _squash(value: object) -> str:
    """Return a folded YAML scalar as a single whitespace-normalised line."""
    return " ".join(str(value).split())


def test_bash_completion_release_is_pinned(defaults: dict[str, object]) -> None:
    """The RPM must be pinned to an explicit version, release, and tag."""
    assert defaults.get("bash_completion_version") == "2.18.0", (
        "the role must pin the upstream bash-completion version"
    )
    assert defaults.get("bash_completion_rpm_release") == "1.el10", (
        "the role must pin the RPM release built for Rocky 10"
    )
    assert defaults.get("bash_completion_release_tag") == "v2.18.0-1", (
        "the role must fetch the asset from a pinned release tag"
    )


def test_bash_completion_evr_keeps_distro_epoch(defaults: dict[str, object]) -> None:
    """The expected EVR keeps Epoch 1 so the pin outranks the distro RPM.

    Dropping the epoch would make the rebuilt 2.18.0 sort below the distro's
    ``1:2.11``, so DNF would refuse the upgrade and ``dnf upgrade`` would pull
    the older package straight back.
    """
    assert _squash(defaults.get("bash_completion_evr")) == (
        "1:{{ bash_completion_version }}-{{ bash_completion_rpm_release }}"
    ), "the pinned EVR must retain Epoch 1 to outrank the distro package"


def test_bash_completion_install_is_gated_on_installed_evr(
    tasks: list[YamlTask],
) -> None:
    """The role compares the installed EVR against the pin before acting.

    The probe must stay non-fatal and run under check mode, otherwise an absent
    package would abort the role instead of resolving to a pending install.
    """
    query = find_yaml_task(tasks, QUERY_TASK)
    assert query.get("check_mode") is False, (
        "the installed RPM probe must execute during check mode"
    )
    assert query.get("changed_when") is False, (
        "the installed RPM probe must not report a configuration change"
    )
    assert query.get("failed_when") is False, (
        "an absent bash-completion RPM must resolve to a pending install"
    )
    assert query.get("register") == "bash_completion_installed", (
        "the RPM probe must expose its result to the installation decision"
    )

    needs_install = find_yaml_task(tasks, NEEDS_INSTALL_TASK)
    fact = task_module(needs_install, "ansible.builtin.set_fact")
    expression = _squash(fact.get("bash_completion_needs_install"))
    assert "bash_completion_installed.rc != 0" in expression, (
        "a failed RPM probe must require the pinned bash-completion RPM"
    )
    assert "bash_completion_installed.stdout != bash_completion_evr" in expression, (
        "a mismatched installed EVR must require the pinned bash-completion RPM"
    )


def test_bash_completion_installs_through_dnf(tasks: list[YamlTask]) -> None:
    """Installing via DNF keeps the package visible to RPM tooling.

    ``disable_gpg_check`` is required because the release RPMs are unsigned;
    integrity is enforced by the checksum on the download instead, so this
    assertion pairs with the checksum test above.
    """
    task = find_yaml_task(tasks, DNF_TASK)
    dnf = task_module(task, "ansible.builtin.dnf")
    assert dnf.get("name") == DOWNLOAD_DEST, "DNF must install the downloaded RPM"
    assert dnf.get("state") == "present", "DNF must ensure the pinned RPM is present"
    assert dnf.get("disable_gpg_check") is True, (
        "DNF must permit the unsigned release RPM after checksum verification"
    )
    assert dnf.get("allow_downgrade") is True, (
        "DNF must allow the pinned RPM to replace a newer package if necessary"
    )
    assert task.get("when") == "bash_completion_download is succeeded", (
        "DNF must run only after the RPM download verifies successfully"
    )


def test_bash_completion_install_block_is_skipped_in_check_mode(
    tasks: list[YamlTask],
) -> None:
    """The install block must not run under check mode.

    ``get_url`` does not write its destination under ``--check``, so the DNF
    step would be handed a path that does not exist.
    """
    block = find_yaml_task(tasks, INSTALL_BLOCK)
    assert block.get("when") == INSTALL_WHEN, (
        "the installation block must not run while check mode leaves no RPM file"
    )
    assert isinstance(block.get("block"), list), (
        "the installation path must group its guarded RPM actions"
    )
    assert isinstance(block.get("rescue"), list), (
        "a failed installation must provide diagnostics before it fails"
    )


def test_bash_completion_check_mode_reports_the_pending_install(
    tasks: list[YamlTask],
) -> None:
    """Check mode reports the install it would perform, and reports it changed."""
    task = find_yaml_task(tasks, CHECK_MODE_REPORT_TASK)
    assert task.get("when") == CHECK_MODE_REPORT_WHEN, (
        "check mode must report only a pending bash-completion installation"
    )
    assert task.get("changed_when") is True, (
        "a pending check-mode installation must report a configuration change"
    )
    assert isinstance(task.get("ansible.builtin.debug"), dict), (
        "check mode must explain the pending bash-completion installation"
    )


def test_bash_completion_verification_is_skipped_while_install_pending(
    tasks: list[YamlTask],
) -> None:
    """Verification must not assert against state check mode has not changed.

    Both the query and the assertion carry the guard: without it on the query,
    the assertion would dereference a result its skipped predecessor never
    registered.
    """
    verify = find_yaml_task(tasks, VERIFY_TASK)
    assert verify.get("when") == VERIFY_WHEN, (
        "RPM verification must skip while check mode leaves an install pending"
    )
    assert verify.get("check_mode") is False, (
        "RPM verification must query the actual installed package state"
    )
    assert verify.get("register") == "bash_completion_verify", (
        "RPM verification must expose its result to the final assertion"
    )

    assertion = find_yaml_task(tasks, ASSERT_TASK)
    assert assertion.get("when") == VERIFY_WHEN, (
        "the final EVR assertion must share the verification state guard"
    )
    assert_config = task_module(assertion, "ansible.builtin.assert")
    that = assert_config.get("that")
    assert isinstance(that, list), "the final EVR assertion must define a predicate"
    assert "bash_completion_verify.stdout == bash_completion_evr" in typ.cast(
        "list[object]", that
    ), "the final EVR assertion must require the pinned bash-completion release"


def test_bash_completion_reports_diagnostics_on_failure(
    tasks: list[YamlTask],
) -> None:
    """A rescue must surface the resolved source before re-failing."""
    failure = find_yaml_task(
        tasks, "Fail with bash-completion installation diagnostics"
    )
    fail_config = task_module(failure, "ansible.builtin.fail")
    message = _squash(fail_config.get("msg"))
    assert "{{ bash_completion_download_url }}" in message, (
        "installation failures must identify the resolved RPM source"
    )
    assert "bash_completion_download" in message, (
        "installation failures must include the download diagnostic"
    )


def test_bash_completion_removes_the_downloaded_rpm(tasks: list[YamlTask]) -> None:
    """The downloaded RPM is cleaned up once DNF has installed it."""
    task = find_yaml_task(tasks, "Remove the downloaded RPM")
    file_config = task_module(task, "ansible.builtin.file")
    assert file_config.get("path") == DOWNLOAD_DEST, (
        "the role must remove the downloaded RPM from its staging path"
    )
    assert file_config.get("state") == "absent", (
        "the downloaded RPM must be removed after installation"
    )


def test_bash_completion_has_rocky10_molecule_coverage() -> None:
    """The install path is exercised by a Rocky 10 Podman scenario.

    The scenario has no ``verify.yml``: what an operator observes is asserted by
    the pytest-bdd scenarios instead, which the Makefile runs against the live
    instance.
    """
    assert (BASH_COMPLETION_MOLECULE / "molecule.yml").is_file(), (
        "the bash-completion role must define its Rocky 10 Molecule scenario"
    )
    assert (BASH_COMPLETION_MOLECULE / "prepare.yml").is_file(), (
        "the Rocky 10 scenario must prepare the distro-package upgrade path"
    )
    assert (BASH_COMPLETION_MOLECULE / "converge.yml").is_file(), (
        "the Rocky 10 scenario must converge the bash-completion role"
    )
    assert not (BASH_COMPLETION_MOLECULE / "verify.yml").exists(), (
        "operator-visible provisioning checks must live in the behaviour suite"
    )
    assert (
        "ansible/ansible_collections/df12/workstation/roles/bash_completion"
        in MAKEFILE.read_text(encoding="utf-8")
    ), "the Molecule gate must execute the bash-completion Rocky 10 scenario"


def test_bash_completion_behaviour_suite_runs_against_the_instance() -> None:
    """The Makefile must run the behaviour suite against the live instance.

    Without the instance name in the environment the scenarios skip, so this
    guards against the Molecule gate silently losing its only end-to-end
    coverage of the provisioned host.
    """
    makefile = MAKEFILE.read_text(encoding="utf-8")
    instance_export = (
        'BASH_COMPLETION_MOLECULE_INSTANCE="bashcomp-rocky10-'
        '$(MOLECULE_INSTANCE_SUFFIX)"'
    )
    assert "tests/test_bash_completion_provisioning_behaviour.py" in makefile, (
        "the Molecule gate must run the provisioning behaviour suite"
    )
    assert instance_export in makefile, (
        "the behaviour suite must receive the live Molecule instance name"
    )
    assert "--destroy=never" in makefile, (
        "the instance must outlive `molecule test` for the behaviour suite to "
        "observe it"
    )


def test_bash_completion_molecule_exercises_check_mode_before_converge() -> None:
    """The scenario runs ``check`` while the pinned RPM is still absent.

    Ordering is the whole point: run after ``converge`` and the host already
    carries the pin, so the pending-install branch would never be reached.
    """
    config = load_yaml_mapping(BASH_COMPLETION_MOLECULE / "molecule.yml")
    scenario = config.get("scenario")
    assert isinstance(scenario, dict), (
        "the Molecule scenario must define its test sequence"
    )
    sequence = typ.cast("dict[str, object]", scenario).get("test_sequence")
    assert isinstance(sequence, list), "the Molecule test sequence must be a list"
    steps = [str(step) for step in typ.cast("list[object]", sequence)]
    assert "check" in steps, "the scenario must exercise check mode"
    assert steps.index("prepare") < steps.index("check") < steps.index("converge"), (
        "check mode must run after the distro RPM is prepared and before convergence"
    )


def test_bash_completion_molecule_prepares_the_distro_package() -> None:
    """Prepare stages the distro RPM so converge exercises the upgrade path."""
    plays = load_yaml_tasks(BASH_COMPLETION_MOLECULE / "prepare.yml")
    assert plays, "prepare.yml must define at least one play"
    play_tasks = plays[0].get("tasks")
    assert isinstance(play_tasks, list), (
        "the prepare play must define package setup tasks"
    )
    task = find_yaml_task(
        typ.cast("list[YamlTask]", play_tasks),
        "Install the distro bash-completion package",
    )
    dnf = task_module(task, "ansible.builtin.dnf")
    assert dnf.get("name") == "bash-completion", (
        "prepare must install the distro bash-completion package before convergence"
    )
    assert dnf.get("state") == "present", (
        "prepare must ensure the distro bash-completion package is installed"
    )
