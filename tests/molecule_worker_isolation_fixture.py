"""Build the disposable Make workspace that exposes worker identity leaks.

The bounded scheduler derives one suffix per scenario and hands it to the
private ``molecule-scenario-*`` target. A command-line ``MOLECULE_INSTANCE_SUFFIX``
on an outer invocation travels through ``MAKEFLAGS`` into that child Make and,
without a scheduler-owned assignment, overrides the derived suffix. Two workers
then share a platform name, a fact cache and an ephemeral directory.

This module owns the workspace a reproduction runs in, and nothing that reaches
a real container runtime: the production ``Makefile`` is symlinked into it, the
two ShellCheck scenario configurations are copied so their platform templates
and cache prefixes can be modelled, and a temporary ``HOME``, log directory and
fake Molecule are created. :mod:`molecule_worker_isolation_runner` drives the
production ``molecule`` target, the real scheduler and GNU Make against that
workspace; only Molecule itself is replaced.

The fake Molecule records one JSON file per process. It records its argument
vector losslessly, the environment the Makefile and scheduler gave it, and the
platform and cache identities its scenario configuration would produce. That
is what makes a shared suffix observable rather than inferred.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios", for the
supported invocation this fixture protects.
"""

from __future__ import annotations

import dataclasses
import json
import shutil
import sys
import typing as typ
from pathlib import Path

REPO_ROOT: typ.Final = Path(__file__).resolve().parents[1]
SCRIPTS_DIRECTORY: typ.Final = REPO_ROOT / "scripts"
RUNNER_SCRIPT: typ.Final = SCRIPTS_DIRECTORY / "molecule_scenario_runner.py"
PRODUCTION_MAKEFILE: typ.Final = REPO_ROOT / "Makefile"

# The two ShellCheck scenarios share one platform template and one cache
# prefix, so a leaked outer suffix is visible as an equal pair on both.
ROLE_DIRECTORY: typ.Final = Path(
    "ansible/ansible_collections/df12/workstation/roles/shellcheck"
)
SCENARIOS: typ.Final = ("rocky10", "rocky10-link")

MODE_GENERATED: typ.Final = "generated"
MODE_ENVIRONMENT: typ.Final = "environment"
MODE_COMMAND_LINE: typ.Final = "command-line"
MODE_MAKEFLAGS: typ.Final = "makeflags"
SUFFIX_MODES: typ.Final = (
    MODE_GENERATED,
    MODE_ENVIRONMENT,
    MODE_COMMAND_LINE,
    MODE_MAKEFLAGS,
)

FAKE_MOLECULE_TEMPLATE: typ.Final = '''\
#!/usr/bin/env python
"""Record one fake Molecule invocation and model the scenario it names."""

import json
import os
import sys
import time
from pathlib import Path

import yaml


def scenario_argument(argv):
    """Return the scenario named after ``-s``."""
    return argv[argv.index("-s") + 1]


def driver_argument(argv):
    """Return the driver named after ``-d``."""
    return argv[argv.index("-d") + 1]


def modelled_identities(scenario_root, scenario, suffix, driver):
    """Return the platform and cache path this scenario would use."""
    path = (
        Path(scenario_root)
        / "ansible/ansible_collections/df12/workstation/roles/shellcheck/molecule"
        / scenario
        / "molecule.yml"
    )
    text = path.read_text(encoding="utf-8")
    text = text.replace("${MOLECULE_INSTANCE_SUFFIX}", suffix)
    text = text.replace("${CONTAINER_DRIVER:-podman}", driver)
    config = yaml.safe_load(text)
    defaults = config["provisioner"]["config_options"]["defaults"]
    return config["platforms"][0]["name"], defaults["fact_caching_connection"]


def wait_for_peer(records, timeout):
    """Wait until two workers have arrived, or report the bounded timeout."""
    ready = records / "ready"
    ready.mkdir(parents=True, exist_ok=True)
    (ready / (str(os.getpid()) + ".ready")).write_text("", encoding="utf-8")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if len(list(ready.iterdir())) >= 2:
            return True
        time.sleep(0.05)
    return False


def main(argv):
    """Record the invocation and return the status the fixture asked for."""
    records = Path(os.environ["WORKER_ISOLATION_RECORDS"])
    scenario_root = os.environ["WORKER_ISOLATION_SCENARIO_ROOT"]
    scenario = scenario_argument(argv)
    driver = driver_argument(argv)
    suffix = os.environ.get("MOLECULE_INSTANCE_SUFFIX", "")
    action = argv[0]
    barrier_passed = None
    exit_code = 0
    if action == "test":
        barrier_passed = wait_for_peer(
            records,
            float(os.environ.get("WORKER_ISOLATION_BARRIER_TIMEOUT", "30")),
        )
        if barrier_passed:
            exit_code = int(os.environ.get("FAKE_MOLECULE_EXIT_CODE", "0"))
        else:
            exit_code = int(os.environ.get("FAKE_MOLECULE_TIMEOUT_CODE", "99"))
    platform, fact_cache = modelled_identities(
        scenario_root, scenario, suffix, driver
    )
    record = {
        "pid": os.getpid(),
        "argv": argv,
        "cwd": os.getcwd(),
        "action": action,
        "scenario": scenario,
        "driver": driver,
        "suffix": suffix,
        "ephemeral_directory": os.environ.get(
            "MOLECULE_EPHEMERAL_DIRECTORY", ""
        ),
        "ownership_marker": os.environ.get(
            "MOLECULE_SCHEDULER_OWNS_CLEANUP", ""
        ),
        "marker": os.environ.get("WORKER_ISOLATION_MARKER", ""),
        "barrier_passed": barrier_passed,
        "platform": platform,
        "fact_cache": fact_cache,
    }
    (records / (str(os.getpid()) + ".json")).write_text(
        json.dumps(record), encoding="utf-8"
    )
    return exit_code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


@dataclasses.dataclass(frozen=True, slots=True)
class FixtureTree:
    """The disposable workspace one reproduction run uses.

    Attributes
    ----------
    root
        Workspace holding the symlinked ``Makefile``, the copied scenarios,
        and the fake Molecule.
    home
        The ``HOME`` the run sees, so no run reads a developer's Ansible state.
    log_directory
        Directory the scheduler retains its logs and telemetry in.
    records_directory
        Directory the fake Molecule writes one JSON record into per process.
    fake_molecule
        Executable that stands in for the real Molecule command.
    """

    root: Path
    home: Path
    log_directory: Path
    records_directory: Path
    fake_molecule: Path

    def records(self) -> tuple[Invocation, ...]:
        """Return every invocation record, ordered by process id.

        Returns
        -------
        tuple[Invocation, ...]
            Recorded invocations, ordered by the process that wrote each one.
        """
        paths = sorted(
            self.records_directory.glob("*.json"), key=lambda path: path.name
        )
        return tuple(
            _invocation_from(json.loads(path.read_text(encoding="utf-8")))
            for path in paths
        )

    def run_suffix(self) -> str:
        """Return the run identity the scheduler stamped on its telemetry.

        Returns
        -------
        str
            Bounded run identity from the run's retained start record.

        Raises
        ------
        AssertionError
            If the run retained no scheduler start record.
        """
        telemetry = self.log_directory / "scheduler-telemetry.jsonl"
        for line in telemetry.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if record.get("operation") == "scheduler.run" and (
                record.get("event") == "start"
            ):
                return typ.cast("str", record["trace"])
        message = f"no scheduler run record in {telemetry}"
        raise AssertionError(message)


@dataclasses.dataclass(frozen=True, slots=True)
class Invocation:
    """One recorded fake-Molecule invocation and the identities it modelled.

    Attributes
    ----------
    pid
        Process that wrote the record.
    argv
        Lossless argument vector the recipe passed to Molecule.
    cwd
        Directory the recipe ran the command from.
    action
        Molecule subcommand, ``test`` or ``destroy``.
    scenario
        Scenario named by ``-s``.
    driver
        Driver named by ``-d``.
    suffix
        ``MOLECULE_INSTANCE_SUFFIX`` the invocation inherited.
    ephemeral_directory
        ``MOLECULE_EPHEMERAL_DIRECTORY`` the invocation inherited.
    ownership_marker
        ``MOLECULE_SCHEDULER_OWNS_CLEANUP`` the invocation inherited.
    marker
        Unrelated override the fixture asked the run to preserve.
    barrier_passed
        Whether both workers met; ``None`` for a destroy invocation.
    platform
        Platform name the scenario configuration models for this suffix.
    fact_cache
        Fact-cache path the scenario configuration models for this suffix.
    """

    pid: int
    argv: tuple[str, ...]
    cwd: str
    action: str
    scenario: str
    driver: str
    suffix: str
    ephemeral_directory: str
    ownership_marker: str
    marker: str
    barrier_passed: bool | None
    platform: str
    fact_cache: str


class _RecordPayload(typ.TypedDict):
    """JSON record the fake Molecule writes for one invocation."""

    pid: int
    argv: list[str]
    cwd: str
    action: str
    scenario: str
    driver: str
    suffix: str
    ephemeral_directory: str
    ownership_marker: str
    marker: str
    barrier_passed: bool | None
    platform: str
    fact_cache: str


def _invocation_from(payload: _RecordPayload) -> Invocation:
    """Return an :class:`Invocation` decoded from one record.

    Returns
    -------
    Invocation
        The invocation the record describes.
    """
    return Invocation(
        pid=payload["pid"],
        argv=tuple(payload["argv"]),
        cwd=payload["cwd"],
        action=payload["action"],
        scenario=payload["scenario"],
        driver=payload["driver"],
        suffix=payload["suffix"],
        ephemeral_directory=payload["ephemeral_directory"],
        ownership_marker=payload["ownership_marker"],
        marker=payload["marker"],
        barrier_passed=payload["barrier_passed"],
        platform=payload["platform"],
        fact_cache=payload["fact_cache"],
    )


def build_fixture(tmp_path: Path) -> FixtureTree:
    """Create the workspace, copied scenarios and fake Molecule.

    Parameters
    ----------
    tmp_path
        Test-provided temporary directory the workspace is built under.

    Returns
    -------
    FixtureTree
        The workspace a reproduction run executes in.
    """
    root = tmp_path / "workspace"
    tree = FixtureTree(
        root=root,
        home=tmp_path / "home",
        log_directory=tmp_path / "logs",
        records_directory=tmp_path / "records",
        fake_molecule=tmp_path / "fake-molecule",
    )
    for directory in (tree.home, tree.log_directory, tree.records_directory):
        directory.mkdir(parents=True, exist_ok=True)
    (root / "Makefile").parent.mkdir(parents=True, exist_ok=True)
    (root / "Makefile").symlink_to(PRODUCTION_MAKEFILE)
    _copy_scenarios(root)
    _write_fake_molecule(tree.fake_molecule)
    return tree


def _copy_scenarios(root: Path) -> None:
    """Copy the two ShellCheck scenario configurations into *root*."""
    for scenario in SCENARIOS:
        destination = root / ROLE_DIRECTORY / "molecule" / scenario
        destination.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(
            REPO_ROOT / ROLE_DIRECTORY / "molecule" / scenario / "molecule.yml",
            destination / "molecule.yml",
        )


def _write_fake_molecule(path: Path) -> None:
    """Write the executable fake Molecule with the running interpreter."""
    body = FAKE_MOLECULE_TEMPLATE.removeprefix("#!/usr/bin/env python\n")
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)
