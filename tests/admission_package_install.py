"""Shared scaffolding for the admission role's package install tests.

The install tests run the real install and legacy-retirement task lists through
the repository's role harness against a disposable home and a stand-in `uv`.
Building that scaffold is bulky and identical for every test module that needs
it, so it lives here: the disposable collection, the `uv` stand-in and the
small readers the behaviour tests assert against.

`uv` is a stand-in because what the role decides, not what `uv` builds, is
under test; the real `uv` runs in the Molecule `admission` scenario. The
stand-in writes the receipt format that `uv` 0.11 produces for a git
requirement, which was observed against the real tool.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
import yaml
from admission_uv_stub import UV_STUB
from conftest import REPO_ROOT
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from role_harness.runner_models import RoleResult

ADMISSION_ROLE = (
    REPO_ROOT / "ansible/ansible_collections/df12/buildlimits/roles/admission"
)
INSTALL_TASKS = ADMISSION_ROLE / "tasks/install.yml"
RETIRE_TASKS = ADMISSION_ROLE / "tasks/retire_legacy.yml"
RELEASE_RETIRE_TASKS = ADMISSION_ROLE / "tasks/release_retire.yml"
ADOPTION_TASKS = ADMISSION_ROLE / "tasks/supervisor_adoption.yml"
UNITS_TASKS = ADMISSION_ROLE / "tasks/units.yml"
DEFAULTS = ADMISSION_ROLE / "defaults/main.yml"
EXECUTABLES = (
    "build-limits-metrics",
    "build-limits-outcome-archive",
    "build-limits-recover",
    "build-limits-rustc",
    "build-limits-rustdoc",
    "build-limits-status",
    "build-limits-supervisor",
)


def role_tasks(path: Path) -> list[dict[str, object]]:
    """Return a task file as data.

    Returns
    -------
    list[dict[str, object]]
        The tasks in document order.
    """
    return typ.cast(
        "list[dict[str, object]]", yaml.safe_load(path.read_text(encoding="utf-8"))
    )


def task_named(path: Path, name: str) -> dict[str, object]:
    """Return the task called *name* from the task file at *path*.

    Returns
    -------
    dict[str, object]
        The parsed task.
    """
    return next(task for task in role_tasks(path) if task["name"] == name)


def role_defaults() -> dict[str, object]:
    """Return the admission role's defaults.

    Returns
    -------
    dict[str, object]
        The defaults, unrendered.
    """
    return typ.cast(
        "dict[str, object]", yaml.safe_load(DEFAULTS.read_text(encoding="utf-8"))
    )


def _disposable_collection(
    tmp_path: Path, role_name: str, task_files: tuple[Path, ...], topics: list[str]
) -> Path:
    """Write a disposable collection role that runs production task files.

    The task files are included by absolute path, so a run uses the production
    task lists themselves rather than copies that could drift. Nothing here
    restarts a service: the handler only records that a topic was notified, so
    the tests can see that the restart path was reached.

    Returns
    -------
    Path
        The collections root to hand to the role harness.
    """
    collections = tmp_path / "ansible_collections"
    role = collections / f"install_tests/contracts/roles/{role_name}"
    (role / "tasks").mkdir(parents=True)
    (role / "handlers").mkdir()
    # The install tasks call this repository's own modules by their full names.
    (collections / "df12").mkdir()
    (collections / "df12/buildlimits").symlink_to(ADMISSION_ROLE.parents[1])
    # Tasks that render templates resolve them against the including role.
    (role / "templates").symlink_to(ADMISSION_ROLE / "templates")
    (role / "tasks/main.yml").write_text(
        yaml.safe_dump([
            {"name": f"Run {path.name}", "ansible.builtin.include_tasks": str(path)}
            for path in task_files
        ]),
        encoding="utf-8",
    )
    (role / "handlers/main.yml").write_text(
        yaml.safe_dump([
            {
                "name": "Record the restart notification",
                "listen": topics,
                "ansible.builtin.copy": {
                    "content": "restart\n",
                    "dest": "{{ admission_home }}/restart-notified",
                    "mode": "0644",
                },
            }
        ]),
        encoding="utf-8",
    )
    return collections


def _harness(tmp_path: Path, role_name: str, collections: Path) -> RoleHarness:
    """Build a role harness over a disposable collection.

    Returns
    -------
    RoleHarness
        A harness that runs *role_name* from *collections*.
    """
    return RoleHarness(
        tmp_path / "runner",
        f"install_tests.contracts.{role_name}",
        config=RoleHarnessConfig(repo_root=tmp_path, collections_path=collections),
    )


def _harness_fixture(
    role_name: str, task_files: tuple[Path, ...], topics: list[str]
) -> cabc.Callable[[Path], RoleHarness]:
    """Make a fixture that runs production task files through a disposable role.

    Returns
    -------
    Callable[[Path], RoleHarness]
        A pytest fixture function taking `tmp_path` and returning the harness.
    """

    def build(tmp_path: Path) -> RoleHarness:
        """Build the harness for one test's temporary directory.

        Returns
        -------
        RoleHarness
            The harness over the disposable collection.
        """
        collections = _disposable_collection(tmp_path, role_name, task_files, topics)
        return _harness(tmp_path, role_name, collections)

    return build


_RESTART_TOPICS = [
    "Restart the admission supervisor",
    "Restart the managed sccache server",
]
# Retirement follows activation in the role; the install role models a
# supervisor that has already been restarted.
install_harness = pytest.fixture(
    _harness_fixture(
        "install",
        (INSTALL_TASKS, RETIRE_TASKS, RELEASE_RETIRE_TASKS),
        _RESTART_TOPICS,
    ),
    name="install_harness",
)
units_harness = pytest.fixture(
    _harness_fixture("units", (UNITS_TASKS,), _RESTART_TOPICS), name="units_harness"
)
pool_harness = pytest.fixture(
    _harness_fixture(
        "pool",
        (ADMISSION_ROLE / "molecule/rocky10/tasks/release_pool.yml",),
        _RESTART_TOPICS[:1],
    ),
    name="pool_harness",
)


@pytest.fixture
def units_write_fault_harness(tmp_path: Path) -> RoleHarness:
    """Run the production unit tasks with a fault after the first write.

    Parameters
    ----------
    tmp_path : Path
        Disposable root for the role and managed home.

    Returns
    -------
    RoleHarness
        A harness whose injected failure interrupts a real write sequence.
    """
    tasks = role_tasks(UNITS_TASKS)
    # A copied task list no longer resolves its relative includes beside the
    # production role, so anchor each one to the task file it names.
    for task in tasks:
        include = task.get("ansible.builtin.include_tasks")
        if isinstance(include, str) and not Path(include).is_absolute():
            task["ansible.builtin.include_tasks"] = str(
                ADMISSION_ROLE / "tasks" / include
            )
    first_write = next(
        index
        for index, task in enumerate(tasks)
        if task["name"] == "Write the supervisor configuration"
    )
    fault: dict[str, object] = {
        "name": "Interrupt after writing the supervisor configuration",
        "ansible.builtin.fail": {"msg": "injected failure after the first write"},
    }
    tasks.insert(first_write + 1, fault)
    fault_file = tmp_path / "units-write-fault.yml"
    fault_file.write_text(yaml.safe_dump(tasks, sort_keys=False), encoding="utf-8")
    collections = _disposable_collection(
        tmp_path, "units_write_fault", (fault_file,), _RESTART_TOPICS
    )
    return _harness(tmp_path, "units_write_fault", collections)


adoption_harness = pytest.fixture(
    _harness_fixture("adopt", (ADOPTION_TASKS,), _RESTART_TOPICS[:1]),
    name="adoption_harness",
)


def units_vars(tmp_path: Path, **overrides: object) -> dict[str, object]:
    """Build role variables for rendering the configuration and units.

    Returns
    -------
    dict[str, object]
        The role defaults, which Ansible renders lazily, with the disposable
        home and any overrides.
    """
    home = tmp_path / "home"
    return {
        **role_defaults(),
        "admission_home": str(home),
        "admission_restart_marker": str(restart_marker(tmp_path)),
        **overrides,
    }


def write_uv_stub(home: Path) -> Path:
    """Install the `uv` stand-in under *home* and return its path.

    Returns
    -------
    Path
        The stub, at `~/.local/bin/uv` where the role's default expects `uv`.
    """
    (home / ".local/bin").mkdir(parents=True, exist_ok=True)
    uv = home / ".local/bin/uv"
    uv.write_text(UV_STUB % {"executables": EXECUTABLES}, encoding="utf-8")
    uv.chmod(0o755)
    return uv


def install_vars(tmp_path: Path, **overrides: object) -> dict[str, object]:
    """Build role variables for an install into a disposable home.

    Returns
    -------
    dict[str, object]
        The variables the install tasks read.
    """
    home = tmp_path / "home"
    uv = write_uv_stub(home)
    defaults = role_defaults()
    variables: dict[str, object] = {
        "admission_home": str(home),
        "admission_bin_dir": str(home / ".local/bin"),
        "admission_releases_dir": str(releases_root(tmp_path)),
        "admission_uv": str(uv),
        "admission_package_repository": defaults["admission_package_repository"],
        "admission_package_rev": defaults["admission_package_rev"],
        "admission_python": defaults["admission_python"],
        "admission_cache_outcomes": defaults["admission_cache_outcomes"],
        "admission_restart_marker": str(restart_marker(tmp_path)),
    }
    return {**variables, **overrides}


def restart_marker(tmp_path: Path) -> Path:
    """Return the file that records a pending supervisor restart.

    Returns
    -------
    Path
        The marker's path under the disposable home.
    """
    return tmp_path / "home/.local/state/buildlimits/restart-pending"


def releases_root(tmp_path: Path) -> Path:
    """Return the directory that holds the side-by-side releases.

    Returns
    -------
    Path
        The releases directory under the disposable home.
    """
    return tmp_path / "home/.local/share/buildlimits-releases"


def active_environment(tmp_path: Path) -> Path:
    """Return the package's tool environment in the release in use.

    Returns
    -------
    Path
        The environment reached through the `current` link.
    """
    return releases_root(tmp_path) / "current/tools/buildlimits"


def tools_root(tmp_path: Path) -> Path:
    """Return the stand-in's uv tool directory.

    Returns
    -------
    Path
        The directory that holds one environment per installed tool.
    """
    return tmp_path / "home/.local/share/uv/tools"


def uv_calls(tmp_path: Path, subcommand: str = "tool install") -> list[str]:
    """Return the recorded `uv` invocations that start with *subcommand*.

    Returns
    -------
    list[str]
        One entry per matching invocation, in order.
    """
    log = tmp_path / "home/.local/bin/uv.log"
    if not log.exists():
        return []
    return [
        line
        for line in log.read_text(encoding="utf-8").splitlines()
        if line.startswith(subcommand)
    ]


def run(
    harness: RoleHarness, variables: dict[str, object], *, check: bool = False
) -> RoleResult:
    """Run the install tasks once, in check mode when asked.

    Returns
    -------
    RoleResult
        The parsed domain result.
    """
    return harness.check(variables) if check else harness.converge(variables)
