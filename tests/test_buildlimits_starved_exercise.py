"""Contract tests for the admission role's automatic-recovery exercise.

The Molecule scenario detaches cached work and lets the starvation trigger
recover admission without an operator command. These tests pin the parts of
that exercise a scenario cannot cheaply show: the fixture drivers are all
installed before they are imported, and the exercise really runs under the
default policy rather than the one the operator-driven exercise pinned.

A sibling module holds the rest of the ``df12.buildlimits`` role contracts,
under the repository's module-size ceiling.
"""

from __future__ import annotations

import re
import typing as typ
from pathlib import Path

from test_yaml_task_utils import find_yaml_task, play_tasks, task_module

REPO_ROOT = Path(__file__).resolve().parents[1]
SCENARIO = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/buildlimits/roles/admission"
    / "molecule/rocky10"
)
FIXTURE_FILES = SCENARIO / "files"
# The task that installs the flat fixture directory, and, in verify.yml, the
# converge that restores the accepted default, the exercise itself, and the two
# acceptance checks that must follow it. Every name is taken from the scenario's
# own task list.
INSTALL_TASK = "Install the fixture programs"
RESTORE_TASK = "Converge with the default starvation recovery policy"
EXERCISE_TASK = "Detach cached work and let the starvation trigger recover admission"
RELEASE_TASK = "Require the automatic recovery to have released the retained work"
CAPACITY_TASK = "Require the pool to be at capacity after the automatic recovery"
# The attributed release runs under the same policy, after the stop path.
ATTRIBUTED_TASK = "Kill waiting cached builds and let attribution return their tokens"
ATTRIBUTED_RELEASE_TASK = (
    "Require attribution to have returned the killed builds' tokens"
)
# The fixture drivers the automatic exercises install and import.
DRIVERS = ("cached_starved.py", "cached_attributed.py", "cached_wait.py")
SIBLING_IMPORT = re.compile(r"^from (\w+) import")


def test_the_starved_exercise_installs_every_module_it_imports() -> None:
    """An uninstalled fixture module fails only inside the Podman scenario.

    The drivers are copied into a flat fixture directory and import each other
    by bare name, so the install list in ``prepare.yml`` is the whole import
    graph. A module the exercise needs but the loop omits would therefore pass
    every local gate and fail at the last one.
    """
    installs = find_yaml_task(play_tasks(SCENARIO / "prepare.yml"), INSTALL_TASK)
    # The install list is a task-level ``loop``, not an argument of the copy
    # module it drives, so the module mapping is checked but not read for it.
    task_module(installs, "ansible.builtin.copy")
    entries = installs.get("loop")
    assert isinstance(entries, list), "the install task must loop over its sources"
    installed = {str(typ.cast("dict[str, object]", entry)["dest"]) for entry in entries}
    for driver in DRIVERS:
        assert driver in installed, driver
        imported = _sibling_imports(driver)
        assert imported, f"{driver} imports no sibling module"
        assert imported <= installed, sorted(imported - installed)


def _sibling_imports(driver: str) -> set[str]:
    """Name the modules a fixture driver imports from beside itself.

    Returns
    -------
    set[str]
        The sibling modules of *driver* that it imports by bare name. Only
        modules that live beside the driver can be missing from the install
        list; the drivers also import the standard library.
    """
    return {
        f"{match.group(1)}.py"
        for line in (FIXTURE_FILES / driver).read_text(encoding="utf-8").splitlines()
        if (match := SIBLING_IMPORT.match(line))
        and (FIXTURE_FILES / f"{match.group(1)}.py").exists()
    }


def test_the_starved_exercise_restores_the_default_policy_first() -> None:
    """The automatic exercise must run under the default, not the pinned policy.

    The operator-driven exercise re-converges with ``manual`` so an automatic
    transaction cannot race its command. Restoring ``starved`` is therefore
    part of the evidence, not setup: without it the exercise would silently be
    measuring the manual policy a second time.
    """
    tasks = play_tasks(SCENARIO / "verify.yml")
    names = [task["name"] for task in tasks]
    converge = find_yaml_task(tasks, RESTORE_TASK)
    exercise = find_yaml_task(tasks, EXERCISE_TASK)
    converge_vars = converge.get("vars")
    assert isinstance(converge_vars, dict), "the converge must set the policy variable"
    assert (
        typ.cast("dict[str, object]", converge_vars)["admission_cache_recovery"]
        == "starved"
    ), "the automatic exercise needs the accepted default policy"
    assert names.index(RESTORE_TASK) < names.index(EXERCISE_TASK), (
        "the default policy is restored before the automatic exercise"
    )
    # The release and capacity checks have to come after the exercise, or they
    # would be answering for the operator-driven recovery that preceded it.
    assert (
        names.index(EXERCISE_TASK)
        < names.index(RELEASE_TASK)
        < names.index(CAPACITY_TASK)
    ), "the automatic exercise is the work the release checks measure"
    command = task_module(exercise, "ansible.builtin.command")
    argv = " ".join(str(part) for part in typ.cast("list[object]", command["argv"]))
    assert "cached_starved.py" in argv, "the default policy drives its own exercise"
    assert "build-limits-recover" not in argv, (
        "the automatic exercise must not run the operator's command"
    )


def test_the_automatic_exercise_requires_independent_stop_evidence() -> None:
    """The automatic exercise must prove the cache stop, not just a phase.

    Attribution can retire the retained work before the recovery tick, so a
    transaction phase alone does not show the stop-and-restart path this
    exercise claims. The playbook therefore requires the restart barrier and
    a changed cache main process as well.
    """
    tasks = play_tasks(SCENARIO / "verify.yml")
    release = find_yaml_task(tasks, RELEASE_TASK)
    assertion = task_module(release, "ansible.builtin.assert")
    conditions = assertion["that"]
    assert isinstance(conditions, list), "the release check is a list of assertions"
    rendered = " ".join(str(condition) for condition in conditions)
    assert ".barrier_seen" in rendered, "the barrier proves the stop was requested"
    assert ".cache_restarted" in rendered, "a new cache process proves the restart"


def test_the_attributed_release_follows_the_settled_stop_path() -> None:
    """Attribution is measured under ``starved``, after the stop path settles.

    Work killed before its compiler spawned leaves nothing visible, so the
    pinned package returns its tokens by attribution, without a transaction.
    The exercise must start from the settled pool the stop path leaves, or its
    release could be the tail of that recovery, and it must not run the
    operator's command that would release the tokens some other way.
    """
    tasks = play_tasks(SCENARIO / "verify.yml")
    names = [task["name"] for task in tasks]
    assert (
        names.index(RESTORE_TASK)
        < names.index(CAPACITY_TASK)
        < names.index(ATTRIBUTED_TASK)
        < names.index(ATTRIBUTED_RELEASE_TASK)
    ), "the attributed release runs after the stop path has settled"
    exercise = find_yaml_task(tasks, ATTRIBUTED_TASK)
    command = task_module(exercise, "ansible.builtin.command")
    argv = " ".join(str(part) for part in typ.cast("list[object]", command["argv"]))
    assert "cached_attributed.py" in argv, "the attributed release has its own driver"
    assert "build-limits-recover" not in argv, (
        "the attributed release must not run the operator's command"
    )
