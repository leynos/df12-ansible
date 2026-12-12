"""Contract tests for how the lody_diagnostics role installs sysdoctor.

The role installs ``sysdoctor`` from its own repository at one pinned commit
instead of copying three scripts and twenty-two modules out of this repository.
The tests pin what keeps that safe on a managed host: the pin is validated
before anything changes, the receipt that uv wrote decides whether to install,
the old loose modules go only after the install has succeeded, and the Lody
commands this repository still owns are untouched.

The receipt decision and the pin assertion are Jinja expressions inside the
task file, so the tests evaluate them with Ansible's own plugins against
representative host observations. Each invariant is paired with a case that must
fail, so a test that no longer discriminates is caught here rather than on a
host.
"""

from __future__ import annotations

import typing as typ

import pytest
from conftest import REPO_ROOT
from lody_diagnostics_fake_uv import FORMER_MODULES
from rust_cleanup_role_support import evaluate
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    iter_yaml_tasks,
    leaf_strings,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/lody_diagnostics"
PINNED_REVISION = "5c2e6f56e23bd8e27459a07c22377a70f2921524"
REPOSITORY = "https://github.com/leynos/sysdoctor"
TOOL_DIRECTORY = "/home/test/.local/share/uv/tools"
BIN_DIRECTORY = "/home/test/.local/bin"
COMMANDS = ("sysdoctor", "sysdoctor-buildlimits", "sysdoctor-cargo-cache")


_MAIN = ROLE / "tasks/main.yml"
_INSTALL = ROLE / "tasks/sysdoctor.yml"
_INSTALL_TASK = "Install the pinned sysdoctor package"
_ASSERT_TASK = "Require a pinned sysdoctor package source"
_DECISION_TASK = "Decide whether the pinned sysdoctor package is installed"
_REMOVAL_TASK = "Remove the copied sysdoctor modules"


def _tasks() -> list[YamlTask]:
    """Return the role's main tasks with the install file expanded in place."""
    expanded: list[YamlTask] = []
    for task in load_yaml_tasks(_MAIN):
        if task.get("ansible.builtin.import_tasks") == "sysdoctor.yml":
            expanded.extend(load_yaml_tasks(_INSTALL))
        else:
            expanded.append(task)
    return expanded


def _names(tasks: list[YamlTask]) -> list[str]:
    """Return the task names in order."""
    return [str(task.get("name")) for task in tasks]


def _receipt(*, rev: str = PINNED_REVISION, python: str = "3.14") -> str:
    """Return the receipt text uv writes for a pinned Git install."""
    return (
        "[tool]\n"
        f'requirements = [{{ name = "sysdoctor", git = "{REPOSITORY}?rev={rev}" }}]\n'
        f'python = "{python}"\n'
    )


_COPIED_RECEIPT = (
    '[tool]\nrequirements = [{ name = "sysdoctor", directory = "/elsewhere" }]\n'
)


def _link(name: str) -> dict[str, object]:
    """Return the stat of a console script that leads into the tool."""
    return {
        "item": name,
        "stat": {
            "exists": True,
            "islnk": True,
            "lnk_source": f"{TOOL_DIRECTORY}/sysdoctor/bin/{name}",
        },
    }


def _script(*, is_executable: bool = True) -> dict[str, object]:
    """Return the stat of a script inside the tool environment."""
    return {"stat": {"exists": True, "isreg": True, "xusr": is_executable}}


def _is_current(
    *,
    receipt: str | None = None,
    links: list[dict[str, object]] | None = None,
    scripts: list[dict[str, object]] | None = None,
) -> object:
    """Evaluate whether the role treats the observed host as current."""
    decision = find_yaml_task(_tasks(), _DECISION_TASK)
    facts = task_module(decision, "ansible.builtin.set_fact")
    variables: dict[str, object] = {
        "lody_diagnostics_sysdoctor_repository": REPOSITORY,
        "lody_diagnostics_sysdoctor_rev": PINNED_REVISION,
        "lody_diagnostics_sysdoctor_python": "3.14",
        "lody_diagnostics_sysdoctor_commands": list(COMMANDS),
        "lody_diagnostics_uv_tool_dir_realpath": {"stdout": TOOL_DIRECTORY},
        "lody_diagnostics_sysdoctor_receipts": {
            "receipts": [{"exists": True, "content": receipt or _receipt()}]
        },
        "lody_diagnostics_sysdoctor_links": {
            "results": [_link(name) for name in COMMANDS] if links is None else links
        },
        "lody_diagnostics_sysdoctor_scripts": {
            "results": [_script() for _ in COMMANDS] if scripts is None else scripts
        },
    }
    return evaluate(facts["lody_diagnostics_sysdoctor_is_current"], variables)


def test_defaults_pin_the_standalone_tool_at_a_full_commit() -> None:
    """The defaults name the public repository and one 40-digit commit."""
    defaults = load_yaml_mapping(ROLE / "defaults/main.yml")

    assert defaults["lody_diagnostics_sysdoctor_repository"] == REPOSITORY, (
        "the role must install from the public repository"
    )
    assert defaults["lody_diagnostics_sysdoctor_rev"] == PINNED_REVISION, (
        "the role must pin the reviewed commit"
    )


def test_argument_spec_repeats_the_pin() -> None:
    """The schema declares both variables with the defaults the role holds."""
    spec = load_yaml_mapping(ROLE / "meta/argument_specs.yml")
    options = typ.cast(
        "dict[str, dict[str, dict[str, dict[str, object]]]]", spec["argument_specs"]
    )["main"]["options"]
    defaults = load_yaml_mapping(ROLE / "defaults/main.yml")

    for name in (
        "lody_diagnostics_sysdoctor_repository",
        "lody_diagnostics_sysdoctor_rev",
    ):
        assert options[name]["default"] == defaults[name], f"{name} drifted"


def test_former_modules_are_the_set_this_repository_installed() -> None:
    """The role retires exactly the twenty-two modules it used to copy."""
    held = load_yaml_mapping(ROLE / "vars/main.yml")[
        "lody_diagnostics_sysdoctor_former_modules"
    ]

    assert len(FORMER_MODULES) == 22, "the recorded set is the 22 modules"
    assert set(typ.cast("list[str]", held)) == FORMER_MODULES, (
        "the role's retirement list differs from what it used to install"
    )
    assert len(typ.cast("list[str]", held)) == len(FORMER_MODULES), (
        "the retirement list repeats a module"
    )


def test_lody_commands_are_still_copied() -> None:
    """The Lody commands and modules remain installed from ``files``."""
    copies = [
        task_module(task, "ansible.builtin.copy")
        for task in iter_yaml_tasks(_tasks())
        if "ansible.builtin.copy" in task
    ]
    items = {
        str(item)
        for task in iter_yaml_tasks(_tasks())
        if "ansible.builtin.copy" in task
        for item in typ.cast("list[object]", task.get("loop", []))
    }

    assert copies, "the role must still copy the Lody commands"
    assert {"lody-session-tree", "lody-session-report"} <= items, (
        "the Lody launchers must still be installed"
    )
    assert not [name for name in items if "sysdoctor" in name], (
        "the role copies a sysdoctor file"
    )


def test_pin_is_validated_before_the_host_changes() -> None:
    """The pin assertion precedes every task that changes the host."""
    names = _names(_tasks())

    assert names.index(_ASSERT_TASK) == 0, (
        "the pin must be asserted before any task changes the host"
    )


def _assertion_verdicts(revision: str, repository: str) -> list[object]:
    """Return each ``that`` clause's verdict for the given pin."""
    guard = task_module(
        find_yaml_task(_tasks(), _ASSERT_TASK), "ansible.builtin.assert"
    )
    variables: dict[str, object] = {
        "lody_diagnostics_sysdoctor_rev": revision,
        "lody_diagnostics_sysdoctor_repository": repository,
    }
    return [evaluate(clause, variables) for clause in typ.cast("list", guard["that"])]


@pytest.mark.parametrize(
    ("revision", "accepted"),
    [
        (PINNED_REVISION, True),
        (PINNED_REVISION.upper(), False),
        (PINNED_REVISION[:39], False),
        (PINNED_REVISION + "0", False),
        ("main", False),
        ("v0.1.0", False),
        ("", False),
    ],
)
def test_pin_assertion_accepts_only_a_full_lower_case_commit(
    revision: str, accepted: bool
) -> None:
    """Every clause holds for a commit and one fails for anything else."""
    verdicts = _assertion_verdicts(revision, REPOSITORY)

    assert all(verdict is True for verdict in verdicts) is accepted, (
        f"{revision!r} was judged {verdicts}"
    )


def test_pin_assertion_requires_a_repository() -> None:
    """An empty repository fails the assertion even with a valid revision."""
    verdicts = _assertion_verdicts(PINNED_REVISION, "")

    assert not all(verdict is True for verdict in verdicts), (
        "an empty repository was accepted"
    )


def test_install_precedes_the_removal_of_the_old_modules() -> None:
    """A failed install stops the run before the old commands are touched."""
    names = _names(_tasks())

    assert names.index(_INSTALL_TASK) < names.index(_REMOVAL_TASK), (
        "the old modules must outlive a failed install"
    )


def test_install_command_pins_the_commit_under_python_3_14() -> None:
    """The install names the Git requirement, the interpreter and the bin dir."""
    install = find_yaml_task(_tasks(), _INSTALL_TASK)
    argv = typ.cast(
        "list[str]", task_module(install, "ansible.builtin.command")["argv"]
    )

    assert argv[1:3] == ["tool", "install"], "the install is a uv tool install"
    assert argv[argv.index("--python") + 1] == (
        "{{ lody_diagnostics_sysdoctor_python }}"
    ), "the interpreter must come from the role's pinned variable"
    assert argv[-1] == (
        "sysdoctor @ git+{{ lody_diagnostics_sysdoctor_repository }}"
        "@{{ lody_diagnostics_sysdoctor_rev }}"
    ), "the requirement must name the repository and the pinned commit"
    assert "--force" in argv, "uv must replace the copied launchers"
    assert "--reinstall" in argv, "uv must rebuild from the pinned commit"
    assert install["when"] == "not lody_diagnostics_sysdoctor_is_current", (
        "an install that is current must not run"
    )
    environment = typ.cast("dict[str, str]", install["environment"])
    assert environment["UV_TOOL_BIN_DIR"] == "{{ lody_diagnostics_bin_dir }}", (
        "uv must link the commands into the directory they always lived in"
    )
    assert (
        load_yaml_mapping(ROLE / "vars/main.yml")["lody_diagnostics_sysdoctor_python"]
        == "3.14"
    ), "the tool needs Python 3.14"


def test_check_mode_reports_the_install_without_running_it() -> None:
    """Check mode shows a change when an install is due and runs no uv."""
    report = find_yaml_task(
        _tasks(), "Report the pinned sysdoctor install in check mode"
    )

    assert report["changed_when"] is True, "a due install is a change"
    clauses = typ.cast("list[str]", report["when"])
    assert "ansible_check_mode" in clauses, "the report is for check mode only"
    assert "not lody_diagnostics_sysdoctor_is_current" in clauses, (
        "a current install is not reported"
    )


def test_current_install_changes_nothing() -> None:
    """A receipt at the pin, three links and executable scripts is current."""
    assert _is_current() is True, "the pinned install must be judged current"


def _swapped(name: str, stat: dict[str, object]) -> list[dict[str, object]]:
    """Return the three link stats with one command's stat replaced."""
    return [
        {"item": item, "stat": stat} if item == name else _link(item)
        for item in COMMANDS
    ]


@pytest.mark.parametrize(
    ("label", "arguments"),
    [
        ("copied-source receipt", {"receipt": _COPIED_RECEIPT}),
        ("other revision", {"receipt": _receipt(rev="0" * 40)}),
        ("other interpreter", {"receipt": _receipt(python="3.12")}),
        (
            "a launcher is the old copied file",
            {"links": _swapped("sysdoctor", {"exists": True, "islnk": False})},
        ),
        (
            "a launcher is missing",
            {"links": _swapped("sysdoctor-cargo-cache", {"exists": False})},
        ),
        (
            "a launcher leads into another tool",
            {
                "links": _swapped(
                    "sysdoctor-buildlimits",
                    {
                        "exists": True,
                        "islnk": True,
                        "lnk_source": f"{TOOL_DIRECTORY}/other/bin/sysdoctor-buildlimits",
                    },
                )
            },
        ),
        (
            "a script is not executable",
            {"scripts": [_script(), _script(is_executable=False), _script()]},
        ),
        (
            "a script is missing",
            {"scripts": [_script(), _script(), {"stat": {"exists": False}}]},
        ),
    ],
)
def test_anything_but_the_pinned_install_triggers_an_install(
    label: str, arguments: dict[str, typ.Any]
) -> None:
    """Each departure from the pinned install is judged not current."""
    assert _is_current(**arguments) is False, f"{label} was judged current"


def test_receipt_comes_from_the_read_only_info_module() -> None:
    """The receipt is read by ``uv_tool_receipt_info`` for the ``sysdoctor`` tool."""
    read = find_yaml_task(_tasks(), "Read the installed sysdoctor receipt")
    arguments = task_module(read, "df12.packaging.uv_tool_receipt_info")

    assert arguments["tools"] == ["sysdoctor"], "the receipt is the tool's own"


def test_old_modules_are_removed_by_explicit_name() -> None:
    """The removal is a loop over the held list, and nothing wider."""
    removal = find_yaml_task(_tasks(), _REMOVAL_TASK)
    arguments = task_module(removal, "ansible.builtin.file")

    assert arguments == {
        "path": "{{ lody_diagnostics_bin_dir }}/{{ item }}",
        "state": "absent",
    }, "only the named file may be removed"
    assert removal["loop"] == "{{ lody_diagnostics_sysdoctor_former_modules }}", (
        "the removal must walk the explicit list"
    )


def test_role_copies_no_sysdoctor_file_to_the_host() -> None:
    """No task reads a sysdoctor file from the role's files tree."""
    strings = [
        text for task in iter_yaml_tasks(_tasks()) for text in leaf_strings(task)
    ]
    copied = [
        text
        for task in iter_yaml_tasks(_tasks())
        if "ansible.builtin.copy" in task
        for text in leaf_strings(task)
        if "sysdoctor" in text
    ]

    assert strings, "the role must still have tasks"
    assert not copied, f"a copy task names sysdoctor: {copied}"
