"""Contracts for the Weave role's post-write enrolment probe.

After writing the managed block the role asks Git, in a scratch repository with
no attributes of its own, what each enrolled extension resolves to. These tests
pin each step of that probe separately: it runs outside check mode only, it
builds its own scratch repository, it queries that repository, it removes the
scratch directory whatever happens, and it never writes the attributes file.
They do not equate ``changed_when: false`` with the absence of side effects:
that setting only suppresses change reporting. ``test_weave_enrolment_behaviour``
exercises the probe against real Git.
"""

import typing as typ

import pytest
from test_weave_role_utils import (
    attributes_task,
    evaluate,
    role_variables,
    with_task_vars,
)
from test_yaml_task_utils import task_module

PROBE_NAME = "Probe the effective user-wide Weave enrolment"
PROBE_ASSERT_NAME = "Assert every enrolled extension resolves to the Weave driver"
SCRATCH_NAME = "Create a scratch directory for the enrolment probe"
INIT_NAME = "Initialize an attribute-free probe repository"
QUERY_NAME = "Resolve the merge attribute for each enrolled extension"
CLEANUP_NAME = "Remove the enrolment probe directory"
SCRATCH_PATH = "/scratch/weave-probe"
# Modules that could write the shared attributes file; the probe may use none.
WRITING_MODULES = (
    "ansible.builtin.blockinfile",
    "ansible.builtin.lineinfile",
    "ansible.builtin.copy",
    "ansible.builtin.template",
)


def _block(name: str) -> list[dict[str, object]]:
    """Return the probe's ``block`` or ``always`` task list called *name*."""
    return typ.cast("list[dict[str, object]]", attributes_task(PROBE_NAME)[name])


def _step(tasks: list[dict[str, object]], name: str) -> dict[str, object]:
    """Return the probe step called *name*."""
    return next(task for task in tasks if task["name"] == name)


def test_probe_runs_only_outside_check_mode() -> None:
    """Check mode writes nothing, so it cannot claim that enrolment holds."""
    assert attributes_task(PROBE_NAME)["when"] == "not ansible_check_mode", (
        "the enrolment probe must not run in check mode"
    )


def test_probe_builds_its_own_scratch_repository() -> None:
    """Setup must create a scratch directory and initialise Git inside it."""
    scratch = task_module(
        _step(_block("block"), SCRATCH_NAME), "ansible.builtin.tempfile"
    )
    assert scratch["state"] == "directory", "the probe needs a scratch directory"
    init = _step(_block("block"), INIT_NAME)
    argv = typ.cast("list[str]", task_module(init, "ansible.builtin.command")["argv"])
    assert argv[:3] == ["git", "init", "--quiet"], "setup must run git init"
    assert "--template=" in argv, (
        "an empty template keeps the repository attribute-free"
    )
    assert argv[-1] == "{{ weave_enrolment_probe_dir.path }}", (
        "git init must target the scratch directory, not the owner's home"
    )


def test_probe_query_asks_git_about_the_scratch_repository() -> None:
    """The query must be ``git -C <scratch> check-attr merge -- <paths>``."""
    probe = attributes_task(PROBE_NAME)
    query = task_module(_step(_block("block"), QUERY_NAME), "ansible.builtin.command")
    context = with_task_vars(probe, role_variables())
    context["weave_enrolment_probe_dir"] = {"path": SCRATCH_PATH}
    argv = evaluate(typ.cast("str", query["argv"]), context)
    variables = role_variables()
    enrolled = typ.cast("list[str]", variables["weave_global_merge_extensions"])
    stem = variables["weave_enrolment_probe_stem"]
    prefix = ["git", "-C", SCRATCH_PATH, "check-attr", "merge", "--"]
    expected = [*prefix, *(f"{stem}.{extension}" for extension in enrolled)]
    assert argv == expected, (
        "the probe must query one probe path per enrolled extension"
    )


def test_probe_removes_its_scratch_directory_whatever_happens() -> None:
    """Cleanup must sit in ``always`` and delete exactly the scratch directory."""
    cleanup = task_module(_step(_block("always"), CLEANUP_NAME), "ansible.builtin.file")
    assert cleanup["path"] == "{{ weave_enrolment_probe_dir.path }}", (
        "cleanup must remove the scratch directory it created"
    )
    assert cleanup["state"] == "absent", "cleanup must delete, not create"
    guard = _step(_block("always"), CLEANUP_NAME)["when"]
    assert guard == "weave_enrolment_probe_dir.path is defined", (
        "cleanup must tolerate a failed scratch-directory creation"
    )


def test_probe_never_writes_the_attributes_file() -> None:
    """No probe step may use a module that writes the shared attributes file."""
    offenders = [
        str(task["name"])
        for task in (*_block("block"), *_block("always"))
        for module in WRITING_MODULES
        if module in task
    ]
    assert not offenders, f"the probe must be read-only on the attributes: {offenders}"


def _probe_passes(stdout_lines: list[str]) -> bool:
    """Evaluate the probe assertion for one ``git check-attr`` result."""
    probe = attributes_task(PROBE_NAME)
    task = attributes_task(PROBE_ASSERT_NAME)
    context = with_task_vars(probe, role_variables())
    context = with_task_vars(task, context)
    context["weave_enrolment_probe"] = {"stdout_lines": stdout_lines}
    constraints = typ.cast(
        "list[str]", task_module(task, "ansible.builtin.assert")["that"]
    )
    return all(bool(evaluate(constraint, context)) for constraint in constraints)


def _probe_lines(**resolved: str) -> list[str]:
    """Return ``git check-attr`` output for the default enrolled extensions."""
    extensions = typ.cast(
        "list[str]", role_variables()["weave_global_merge_extensions"]
    )
    return [
        f"weave-enrolment-probe.{extension}: merge: {resolved.get(extension, 'weave')}"
        for extension in extensions
    ]


@pytest.mark.parametrize(
    ("overrides", "passes"),
    [
        ({}, True),
        ({"rs": "unspecified"}, False),
        ({"py": "unset"}, False),
        ({"ts": "text"}, False),
        ({"tsx": "weave-custom"}, False),
    ],
)
def test_enrolment_probe_requires_weave_for_every_extension(
    overrides: dict[str, str], *, passes: bool
) -> None:
    """An override of any enrolled type must fail the converge."""
    assert _probe_passes(_probe_lines(**overrides)) is passes, (
        f"the probe must treat {overrides!r} as passing={passes}"
    )
