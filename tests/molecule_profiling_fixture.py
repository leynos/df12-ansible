"""The disposable scenario the profiling suite runs, and how it is run.

The suite in :mod:`test_molecule_profiling_behaviour` proves the callback seam
by driving a real Molecule invocation, and this module owns everything that
invocation needs: the role copied out of the repository, the temporary
``HOME``, the generated Makefile the scheduler is pointed at, the environment
it runs in, and the scheduler subprocess itself.

Two properties matter to every caller. The run is hermetic -- the role is
copied into a temporary directory rather than run in place, ``HOME`` is a
temporary directory, and every ``ANSIBLE_*`` variable is dropped -- so no run
of the suite can read or write a developer's Ansible state, containers or
services. And the run is the real thing: the scheduler is the production entry
point, the target carries the production scenario prefix, and the runner is the
uv-managed Molecule the container gate installs rather than a stand-in.

Reading the variable that names that runner is what tells the contract guard
in :mod:`test_molecule_profiling_contract` which tests cannot run under a bare
``make test``, and the guard follows calls within one file. The read therefore
stays in the suite, and the runner arrives here as a parameter of every entry
point that needs it, so exactly one place decides whether a run is possible.
See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

import dataclasses
import os
import re
import shutil

# ruff: ignore[suspicious-subprocess-import] - the suite runs the production
# scheduler as a child process, which is the only way to prove the callback
# seam end to end.
import subprocess
import sys
import typing as typ
from pathlib import Path

from profiling_verification import transcript_path

REPO_ROOT: typ.Final = Path(__file__).resolve().parents[1]
SCRIPTS_DIRECTORY: typ.Final = REPO_ROOT / "scripts"
RUNNER_SCRIPT: typ.Final = SCRIPTS_DIRECTORY / "molecule_scenario_runner.py"

# The scheduler names the target it is asked for, and it is a script rather
# than an installed package, so the directory is added to the path the same way
# ``scripts/tests/conftest.py`` does for its own tests.
if str(SCRIPTS_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIRECTORY))

from molecule_scenario_policy import (  # ruff: ignore[module-import-not-at-top-of-file] - path set above.
    SCENARIO_TARGET_PREFIX,
    scenario_cleanup_target,
)

FIXTURE_ROOT: typ.Final = REPO_ROOT / "tests" / "fixtures" / "molecule_profiling"
ROLE_NAME: typ.Final = "ordinary"
SCENARIO: typ.Final = "rocky10"
SUFFIX: typ.Final = "profiling-suite"
DRIVER: typ.Final = "default"
# The target the scheduler is asked to run, and the cleanup target it calls on
# the run's behalf. The target carries the production prefix so the run
# exercises the real naming rule rather than a name of the suite's own
# invention, and it lands in the retained log under the same bounded
# identifier the gate's logs use.
SCENARIO_TARGET: typ.Final = f"{SCENARIO_TARGET_PREFIX}{SUFFIX}-{SCENARIO}"
CLEANUP_TARGET: typ.Final = scenario_cleanup_target(SCENARIO_TARGET)
RUN_SUFFIX: typ.Final = f"{SUFFIX}-suite"
# The scheduler runs its own modules, so the interpreter this suite was started
# with is the right one: ``make test-molecule-profiling`` invokes it through the
# uv environment that carries the repository's test dependencies.
CONFIGURE_COMMAND: typ.Final[tuple[str, ...]] = (
    sys.executable,
    "-m",
    "ansible.cli.config",
    "dump",
    "--only-changed",
)
PROFILE_LIMIT_ENV_VARIABLE: typ.Final = "PROFILE_TASKS_TASK_OUTPUT_LIMIT"
# The callback's summary lists only ``output_limit`` tasks, twenty by default.
# The fixture asks for every task so the summary is not truncated, and the
# contract tests keep the production scenarios inside the default; see
# ``tests/test_molecule_profiling_contract.py``.
PROFILE_TASK_LIMIT: typ.Final = "1000"
# ``ansible.posix`` is not vendored in this repository's collection tree, so the
# suite resolves it from the installed collection root the gate's
# ``molecule-dependencies`` step populates. ``_clean_environment`` drops every
# ``ANSIBLE_*`` variable, and the run's ``HOME`` is a temporary directory, so
# the collection root has to be exported explicitly rather than inherited or
# discovered from ``~/.ansible``.
INSTALLED_COLLECTIONS: typ.Final = Path.home() / ".ansible" / "collections"
COLLECTIONS_PATH_VARIABLE: typ.Final = "ANSIBLE_COLLECTIONS_PATH"
# Molecule's own progress output is not under test; the timeout only bounds a
# hung subprocess so the suite fails rather than waiting for the job ceiling.
MOLECULE_TIMEOUT_SECONDS: typ.Final = 600

CONTROL_SEQUENCE: typ.Final = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# Molecule writes its generated state under this root, named by the scenario's
# bounded suffix. The scheduler composes the path itself from ``Path.home()``,
# so the suite locates the state directory rather than reconstructing the rule.
STATE_ROOT_PARTS: typ.Final = (".ansible", "tmp", "dev-env-rocky-molecule-state")

__all__ = [
    "CLEANUP_TARGET",
    "CONFIGURE_COMMAND",
    "CONTROL_SEQUENCE",
    "DRIVER",
    "FIXTURE_ROOT",
    "INSTALLED_COLLECTIONS",
    "MOLECULE_TIMEOUT_SECONDS",
    "PROFILE_LIMIT_ENV_VARIABLE",
    "PROFILE_TASK_LIMIT",
    "REPO_ROOT",
    "ROLE_NAME",
    "RUNNER_SCRIPT",
    "RUN_SUFFIX",
    "SCENARIO",
    "SCENARIO_TARGET",
    "SCRIPTS_DIRECTORY",
    "SUFFIX",
    "FixtureTree",
    "build_fixture",
    "configuration_dump",
    "run_scheduler",
]


@dataclasses.dataclass(frozen=True, slots=True)
class FixtureTree:
    """The disposable scenario and the directories a run of it may write to.

    Attributes
    ----------
    role_directory
        The role the scenario belongs to, copied out of the repository.
    home
        The ``HOME`` the run sees, so no run reads or writes the developer's
        Ansible state.
    state_root
        The temporary directory the playlist's marker files land in.
    log_directory
        The run's log directory, as the scheduler was told about it.
    """

    role_directory: Path
    home: Path
    state_root: Path
    log_directory: Path

    def state_directory(self) -> Path:
        """Return the scenario state directory the scheduler generated.

        Molecule's generated ``ansible.cfg``, inventory and scenario state all
        live here. The scheduler composes the path from ``Path.home()`` and
        the scenario's bounded suffix, so this locates it rather than
        restating that rule.

        Returns
        -------
        Path
            The directory the run generated its configuration under.
        """
        root = self.home.joinpath(*STATE_ROOT_PARTS)
        directories = [path for path in root.iterdir() if path.is_dir()]
        assert len(directories) == 1, (  # ruff: ignore[assert] - test helper assertion
            f"one run must generate one state directory under {root}; "
            f"found {[path.name for path in directories]}"
        )
        return directories[0]

    def log_path(self) -> Path:
        """Return the log the scheduler retained for this scenario.

        Returns
        -------
        Path
            The single log holding every action the scenario ran.
        """
        return transcript_path(self.log_directory, SCENARIO_TARGET)

    def transcript(self) -> str:
        """Return the retained log with control sequences removed.

        Returns
        -------
        str
            Everything the scenario wrote, actions and playbook output alike.
        """
        return CONTROL_SEQUENCE.sub("", self.log_path().read_text(encoding="utf-8"))

    def generated_config(self) -> str:
        """Return the ``ansible.cfg`` Molecule rendered for the scenario.

        Returns
        -------
        str
            The generated configuration.
        """
        return (self.state_directory() / "ansible.cfg").read_text(encoding="utf-8")


def _copy_role(tmp_path: Path) -> Path:
    """Copy the disposable role into the test's temporary directory.

    Molecule writes ``.ansible`` and cache directories beside the scenario it
    runs, so the scenario is copied rather than run in place: a run must not
    be able to leave anything in the repository.

    Returns
    -------
    Path
        The copied role directory.
    """
    destination = tmp_path / "roles" / ROLE_NAME
    shutil.copytree(FIXTURE_ROOT / "roles" / ROLE_NAME, destination)
    return destination


def _write_scenario_target(tree: FixtureTree, runner: str) -> Path:
    """Write the Makefile that runs the fixture scenario.

    The scheduler starts a Make target rather than a Molecule command, so the
    fixture needs its own Makefile. Both targets recreate what the
    repository's own do: change into the role, export the instance suffix and
    driver, and run the scenario. ``--destroy=never`` is the contract between
    the scenario target and the scheduler, which owns abnormal-exit cleanup
    rather than racing the target for it, so the scheduler calls the cleanup
    target instead and the log records that it did.

    Returns
    -------
    Path
        Directory to run the scheduler from, holding the generated Makefile.
    """
    makefile = tree.role_directory / "Makefile"
    invocation = f"{runner} test -s {SCENARIO} -d {DRIVER}"
    teardown = f"{runner} destroy -s {SCENARIO} -d {DRIVER}"
    makefile.write_text(
        f"{SCENARIO_TARGET}:\n"
        f"\tcd {tree.role_directory} && \\\n"
        f"\t  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \\\n"
        f"\t  CONTAINER_DRIVER={DRIVER} \\\n"
        f"\t  {invocation} --destroy=never\n"
        f"\n"
        f"{CLEANUP_TARGET}:\n"
        f"\tcd {tree.role_directory} && \\\n"
        f"\t  MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX) \\\n"
        f"\t  CONTAINER_DRIVER={DRIVER} \\\n"
        f"\t  {teardown}\n",
        encoding="utf-8",
    )
    return tree.role_directory


def build_fixture(tmp_path: Path, *, runner: str, fail: bool) -> FixtureTree:
    """Create the directories one run of the scenario uses.

    Returns
    -------
    FixtureTree
        The copied role and the directories the run may write to.
    """
    tree = FixtureTree(
        role_directory=_copy_role(tmp_path),
        home=tmp_path / "home",
        state_root=tmp_path / ("fail" if fail else "pass"),
        log_directory=tmp_path / "logs",
    )
    for directory in (tree.home, tree.state_root, tree.log_directory):
        directory.mkdir(parents=True, exist_ok=True)
    _write_scenario_target(tree, runner)
    if fail:
        _install_failing_role(tree)
    return tree


def _clean_environment() -> dict[str, str]:
    """Return the environment a fixture run starts from.

    Every ``ANSIBLE_*`` variable is dropped so the run reads only the
    configuration Molecule generates, ``PYTHONPATH`` is dropped so the
    scheduler's Make child cannot import this repository's tests, and
    ``CONTAINER_DRIVER`` is cleared so the scenario has to be told its driver
    explicitly.

    Returns
    -------
    dict[str, str]
        The environment, before the run's own variables are added.
    """
    return {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("ANSIBLE_")
        and name not in {"PYTHONPATH", "CONTAINER_DRIVER"}
    }


def _run_environment(tree: FixtureTree) -> dict[str, str]:
    """Return the full environment for one fixture run.

    Returns
    -------
    dict[str, str]
        The environment the scheduler subprocess sees.
    """
    environment = _clean_environment()
    environment |= {
        "HOME": str(tree.home),
        # The run's HOME is a temporary directory, so the collection tree the
        # gate installs is not discoverable the usual way. It is exported for
        # the scheduler and every child it starts.
        COLLECTIONS_PATH_VARIABLE: str(INSTALLED_COLLECTIONS),
        PROFILE_LIMIT_ENV_VARIABLE: PROFILE_TASK_LIMIT,
        "PROFILING_CONVERGE_PATH": str(tree.state_root / "converge.marker"),
        "PROFILING_VERIFY_PATH": str(tree.state_root / "verify.marker"),
    }
    return environment


def run_scheduler(
    tree: FixtureTree, *, runner: str, target: str, run_suffix: str
) -> int:
    """Run the fixture scenario through the scheduler and return its status.

    Returns
    -------
    int
        The scheduler process's exit status.
    """
    # ruff: ignore[subprocess-without-shell-equals-true] - a fixed argument
    # vector naming the interpreter and the production scheduler script.
    completed = subprocess.run(
        [
            sys.executable,
            str(RUNNER_SCRIPT),
            "--jobs",
            "1",
            "--run-suffix",
            run_suffix,
            "--log-directory",
            str(tree.log_directory),
            "--make",
            "make",
            target,
        ],
        check=False,
        cwd=tree.role_directory,
        env=_run_environment(tree),
        capture_output=True,
        text=True,
        timeout=MOLECULE_TIMEOUT_SECONDS,
    )
    (tree.log_directory / "suite.out").write_text(
        completed.stdout + completed.stderr, encoding="utf-8"
    )
    return completed.returncode


def _install_failing_role(tree: FixtureTree) -> None:
    """Replace the role's tasks with one that always fails."""
    (tree.role_directory / "tasks" / "main.yml").write_text(
        "---\n"
        "- name: Render the marker file\n"
        "  ansible.builtin.fail:\n"
        '    msg: "the profiling fixture fails on purpose"\n',
        encoding="utf-8",
    )


def configuration_dump(tree: FixtureTree) -> str:
    """Return ``ansible-config dump`` for the generated configuration.

    Returns
    -------
    str
        The resolved, changed configuration Ansible reports.
    """
    environment = _run_environment(tree)
    environment["ANSIBLE_CONFIG"] = str(tree.state_directory() / "ansible.cfg")
    # ruff: ignore[subprocess-without-shell-equals-true] - the installed
    # Ansible configuration dump, run from a fixed argument vector.
    completed = subprocess.run(
        CONFIGURE_COMMAND,
        check=True,
        env=environment,
        capture_output=True,
        text=True,
        timeout=MOLECULE_TIMEOUT_SECONDS,
    )
    return completed.stdout
