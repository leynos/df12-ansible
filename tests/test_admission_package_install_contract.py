"""Static contracts for how the admission role installs `buildlimits`.

The behaviour tests show what the role does against a stand-in `uv`. These
contracts pin the shape that cannot be seen from a run: the pin has one home
and a well-formed value, the install is the one forced, interpreter-pinned
`uv tool install`, the supervisor restart is the graceful one, and nothing of
the retired staging machinery remains in the role or the site wiring.
"""

from __future__ import annotations

import collections.abc as cabc
import re
import typing as typ
from pathlib import Path

import yaml
from admission_package_install import (
    ADMISSION_ROLE,
    INSTALL_TASKS,
    RETIRE_TASKS,
    role_defaults,
    role_tasks,
    task_named,
)
from conftest import REPO_ROOT

INSTALL_ARGV = [
    "{{ admission_uv }}",
    "tool",
    "install",
    "--python",
    "{{ admission_python }}",
    "--reinstall",
    "--force",
    "--compile-bytecode",
    "buildlimits @ git+{{ admission_package_repository }}@{{ admission_package_rev }}",
]
COMMIT = re.compile(r"^[0-9a-f]{40}$")
ANSIBLE_TREE = REPO_ROOT / "ansible"
TEXT_SUFFIXES = {".yml", ".yaml", ".j2", ".md", ".py", ".toml", ".cfg", ".ini"}


def tree_files() -> cabc.Iterator[Path]:
    """Yield the tracked-looking text files under the Ansible tree.

    Yields
    ------
    Path
        Each text file, skipping generated collection and cache directories.
    """
    for path in ANSIBLE_TREE.rglob("*"):
        parts = set(path.parts)
        if parts & {"__pycache__", ".molecule-collections", ".uv-cache"}:
            continue
        if path.is_file() and path.suffix in TEXT_SUFFIXES:
            yield path


def argv_of(task: dict[str, object]) -> list[str]:
    """Return a command task's argument vector.

    Returns
    -------
    list[str]
        The `argv` list of an `ansible.builtin.command` task.
    """
    command = typ.cast("dict[str, object]", task["ansible.builtin.command"])
    return typ.cast("list[str]", command["argv"])


def test_the_pin_is_a_full_commit_with_one_home() -> None:
    """The commit is 40 lower-case digits and appears once under `ansible/`."""
    defaults = role_defaults()
    revision = typ.cast("str", defaults["admission_package_rev"])
    assert COMMIT.match(revision), "an abbreviation or ref would not pin the code"
    homes = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in tree_files()
        if revision in path.read_text(encoding="utf-8", errors="replace")
    ]
    defaults_file = (
        "ansible/ansible_collections/df12/buildlimits/roles/admission/defaults/main.yml"
    )
    assert homes == [defaults_file], "bumping the pin must be a one-line change"


def test_the_package_comes_from_the_standalone_repository_on_python_3_14() -> None:
    """The source defaults name leynos/buildlimits and the supported interpreter."""
    defaults = role_defaults()
    assert defaults["admission_package_repository"] == (
        "https://github.com/leynos/buildlimits"
    ), "the source repository must be leynos/buildlimits"
    assert defaults["admission_python"] == "3.14", (
        "the package requires Python 3.14 or newer"
    )


def test_the_retired_staging_variables_are_gone() -> None:
    """Nothing in the role or the site still names the staged source."""
    retired = ("admission_package_source", "admission_source_dir")
    offenders = [
        f"{path.relative_to(REPO_ROOT)}: {name}"
        for path in tree_files()
        for name in retired
        if name in path.read_text(encoding="utf-8", errors="replace")
    ]
    assert offenders == [], f"the staging variables must be removed: {offenders}"


def test_nothing_transfers_the_package_from_the_controller() -> None:
    """The role installs from the pinned source; it does not rsync a tree."""
    tasks = yaml.safe_dump(role_tasks(INSTALL_TASKS))
    assert "synchronize" not in tasks, "no controller-to-host transfer remains"
    assert "delegate_to" not in tasks, "the install runs on the managed host only"


def test_the_install_is_one_forced_interpreter_pinned_uv_tool_install() -> None:
    """`--force` takes over the old links; `--python` selects the interpreter."""
    task = task_named(INSTALL_TASKS, "Install the pinned buildlimits package")
    assert argv_of(task) == INSTALL_ARGV, (
        "the install must be the one forced, interpreter-pinned uv tool install"
    )
    assert task["when"] == "admission_release_plan.build", (
        "uv runs only when a release has to be built"
    )
    environment = typ.cast("dict[str, str]", task["environment"])
    assert environment["UV_TOOL_BIN_DIR"] != "{{ admission_bin_dir }}", (
        "uv given the public bin directory would delete the links before building"
    )
    switch = task_named(INSTALL_TASKS, "Switch the public links to the release")
    assert switch["notify"] == "Restart the admission supervisor", (
        "a changed release must restart the supervisor"
    )
    assert "not admission_install_is_current" in str(switch["when"]), (
        "only a current install is left alone"
    )


def test_the_install_and_retirement_never_use_uv_tool_uninstall() -> None:
    """Uninstalling the old tool would delete the links the new tool owns."""
    for path in (INSTALL_TASKS, RETIRE_TASKS):
        assert "uninstall" not in yaml.safe_dump(role_tasks(path)), path.name


def test_retirement_removes_only_the_roles_own_legacy_paths() -> None:
    """The old tool environment and staged tree go; nothing else is named."""
    task = task_named(RETIRE_TASKS, "Remove the retired vendored-package paths")
    removal = typ.cast("dict[str, object]", task["ansible.builtin.file"])
    assert removal["state"] == "absent", "retirement must remove paths, not move them"
    assert removal["path"] == "{{ item }}", (
        "retirement must act on the looped legacy path"
    )
    assert task["loop"] == [
        "{{ admission_uv_tool_dir.stdout }}/build-limits",
        "{{ admission_home }}/.local/src/build-limits",
    ], "retirement must name exactly the environment and the staged tree"


def test_retirement_follows_a_verified_supervisor_start() -> None:
    """The old environment outlives every supervisor that could still import it."""
    tasks = role_tasks(ADMISSION_ROLE / "tasks/activate.yml")
    names = [str(task["name"]) for task in tasks]
    retire = names.index("Retire the vendored package's tool environment")
    require = names.index("Require that no supervisor restart is pending")
    assert retire > names.index("Enable and start the supervisor"), (
        "retirement must follow the supervisor start"
    )
    assert retire > names.index("Verify the supervisor"), (
        "a failed verification must leave the old environment in place"
    )
    assert require < retire, "health alone must not authorize the retirement"
    assert "'require'" in str(tasks[require]), (
        "the adoption check must be the strict one"
    )
    assert "retire_legacy.yml" in str(tasks[retire]), (
        "the retirement tasks must be the legacy retirement file"
    )


def test_a_pending_restart_is_queued_before_activation() -> None:
    """Deferred or interrupted activation is completed by the next activating run."""
    tasks = role_tasks(ADMISSION_ROLE / "tasks/activate.yml")
    names = [str(task["name"]) for task in tasks]
    notify = names.index("Check whether a supervisor restart is still pending")
    flush = names.index(
        "Apply pending service changes with a graceful supervisor restart"
    )
    assert notify < flush, (
        "the stale-supervisor restart must be queued before the flush"
    )
    assert "'notify'" in str(tasks[notify]), (
        "the first adoption check must queue a restart"
    )


def test_the_supervisor_handler_is_the_graceful_restart() -> None:
    """One handler restarts through systemd on both existing notification topics."""
    handlers = yaml.safe_load(
        (ADMISSION_ROLE / "handlers/main.yml").read_text(encoding="utf-8")
    )
    restart = next(
        handler
        for handler in handlers
        if "buildlimits-supervisor.service" in str(handler)
    )
    assert argv_of(restart) == [
        "systemctl",
        "--user",
        "restart",
        "buildlimits-supervisor.service",
    ], "the handler must run the graceful systemctl restart"
    assert restart["listen"] == [
        "Restart the admission supervisor",
        "Restart the managed sccache server",
    ], "a changed cache unit is applied by the supervisor's start-up"
    assert "ansible.builtin.assert" not in str(handlers), (
        "the restart is no longer refused behind an operator-coordinated stop"
    )
    assert restart["when"] == "admission_activate | bool", (
        "the restart must run only when the role activates services"
    )
    assert restart["async"] and restart["poll"], (
        "the restart waits for running compiles and must keep the session alive"
    )


def test_the_gates_no_longer_require_rsync_on_the_controller() -> None:
    """The Makefile's tool check and prerequisites dropped the transfer helper."""
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert "rsync" not in makefile, "no gate needs the package-transfer helper"


def test_the_marker_is_cleared_only_after_the_restart_succeeds() -> None:
    """A failed restart must leave the marker for the next run."""
    handlers = yaml.safe_load(
        (ADMISSION_ROLE / "handlers/main.yml").read_text(encoding="utf-8")
    )
    names = [handler["name"] for handler in handlers]
    assert names.index("Clear the pending-restart marker") > names.index(
        "Restart the supervisor gracefully"
    ), "the marker must be cleared after the restart, never before"
    clear = handlers[names.index("Clear the pending-restart marker")]
    assert clear["ansible.builtin.file"]["state"] == "absent", (
        "clearing the marker removes the file"
    )
    assert names.index(
        "Reload the owner's user manager before restarting"
    ) < names.index("Restart the supervisor gracefully"), (
        "systemctl restart does not reread a unit changed by an earlier run"
    )


def test_the_marker_is_written_before_what_it_records_is_changed() -> None:
    """An interruption between a change and its record must not lose the record."""
    install = [str(task["name"]) for task in role_tasks(INSTALL_TASKS)]
    assert install.index(
        "Record that the supervisor must be restarted"
    ) < install.index("Install the pinned buildlimits package"), (
        "the install must be recorded first"
    )
    units = [
        str(task["name"]) for task in role_tasks(ADMISSION_ROLE / "tasks/units.yml")
    ]
    record = units.index("Record that the supervisor must be restarted")
    for write in (
        "Write the supervisor configuration",
        "Install the admission slice and supervisor units",
        "Install the managed sccache server unit",
    ):
        assert record < units.index(write), f"{write} must follow the record"
