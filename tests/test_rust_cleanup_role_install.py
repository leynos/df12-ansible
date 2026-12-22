"""Contract tests for how the rust_cleanup role installs the standalone tool.

The role installs ``rust-cleanup`` from its own repository at one pinned commit
instead of copying a package out of this repository. The tests pin what keeps
that safe on a managed host: the pin is validated before anything changes, the
receipt that uv wrote decides whether to install, the install precedes the
service and timer, and the copied tree the old role staged is retired.

The receipt decision and the pin assertion are Jinja expressions inside the
task file, so the tests evaluate them with Ansible's own ``search``, ``match``
and ``regex_escape`` plugins against representative receipts. Each invariant is
paired with a case that must fail, so a test that no longer discriminates is
caught here rather than on a host.
"""

from __future__ import annotations

import re
import typing as typ

import pytest
from rust_cleanup_role_support import ROLE, evaluate
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    iter_yaml_tasks,
    leaf_strings,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

# PLACEHOLDER until the release with --unleased-on-refusal is pinned.
PINNED_REVISION = "f" * 40
REPOSITORY = "https://github.com/leynos/rust-cleanup"
TOOL_DIRECTORY = "/home/test/.local/share/uv/tools"
ENTRYPOINT = "/home/test/.local/bin/rust-cleanup"
TOOL_SCRIPT = f"{TOOL_DIRECTORY}/rust-cleanup/bin/rust-cleanup"

_MAIN = ROLE / "tasks/main.yml"
_INSTALL = ROLE / "tasks/install.yml"
_SERVICE_TASK = "Install rust-cleanup systemd user service"
_INSTALL_TASK = "Install the pinned rust-cleanup package"
_ASSERT_TASK = "Require a pinned rust-cleanup package source"
_DECISION_TASK = "Decide whether the pinned rust-cleanup package is installed"


def _tasks() -> list[YamlTask]:
    """Return the role's main tasks with the install file expanded in place."""
    expanded: list[YamlTask] = []
    for task in load_yaml_tasks(_MAIN):
        if (
            "ansible.builtin.import_tasks" in task
            and task["ansible.builtin.import_tasks"] == "install.yml"
        ):
            expanded.extend(load_yaml_tasks(_INSTALL))
        else:
            expanded.append(task)
    return expanded


def _names(tasks: list[YamlTask]) -> list[str]:
    """Return the task names in order."""
    return [str(task.get("name")) for task in tasks]


def _receipt(*, rev: str = PINNED_REVISION, python: str = "3.14") -> str:
    """Return the receipt text uv 0.13 writes for a pinned Git install."""
    return (
        "[tool]\n"
        f'requirements = [{{ name = "rust-cleanup", git = "{REPOSITORY}?rev={rev}" }}]\n'
        f'python = "{python}"\n'
        "entrypoints = [\n"
        f'    {{ name = "rust-cleanup", install-path = "{ENTRYPOINT}", '
        'from = "rust-cleanup" },\n'
        "]\n"
    )


_COPIED_SOURCE_RECEIPT = (
    "[tool]\n"
    'requirements = [{ name = "rust-cleanup", directory = '
    '"/home/test/.local/src/rust-cleanup" }]\n'
    "entrypoints = [\n"
    f'    {{ name = "rust-cleanup", install-path = "{ENTRYPOINT}", '
    'from = "rust-cleanup" },\n'
    "]\n"
)


def _decision_variables(
    *,
    receipt: str | None,
    link_source: str | None,
    is_executable: bool,
) -> dict[str, object]:
    """Return the facts the decision task reads, for one observed host."""
    link = (
        {"exists": False}
        if link_source is None
        else {"exists": True, "islnk": True, "lnk_source": link_source}
    )
    script = {"exists": True, "isreg": True, "xusr": is_executable}
    return {
        "rust_cleanup_package_repository": REPOSITORY,
        "rust_cleanup_package_rev": PINNED_REVISION,
        "rust_cleanup_python": "3.14",
        "rust_cleanup_uv_tool_dir_realpath": {"stdout": TOOL_DIRECTORY},
        "rust_cleanup_receipts": {
            "receipts": [
                {
                    "name": "rust-cleanup",
                    "exists": receipt is not None,
                    "content": receipt or "",
                }
            ]
        },
        "rust_cleanup_entrypoint_stat": {"stat": link},
        "rust_cleanup_tool_script_stat": {"stat": script},
    }


def _is_current(
    *,
    receipt: str | None,
    link_source: str | None = TOOL_SCRIPT,
    is_executable: bool = True,
) -> object:
    """Evaluate whether the role would treat the observed host as current."""
    decision = find_yaml_task(_tasks(), _DECISION_TASK)
    facts = task_module(decision, "ansible.builtin.set_fact")
    variables = _decision_variables(
        receipt=receipt, link_source=link_source, is_executable=is_executable
    )
    return evaluate(facts["rust_cleanup_install_is_current"], variables)


def test_defaults_pin_the_standalone_tool_at_a_full_commit() -> None:
    """The defaults name the public repository and one 40-digit commit."""
    defaults = load_yaml_mapping(ROLE / "defaults/main.yml")

    assert defaults["rust_cleanup_package_repository"] == REPOSITORY, (
        "the contract does not hold: defaults['rust_cleanup_package_repository'] == REPOSITORY"
    )
    assert defaults["rust_cleanup_package_rev"] == PINNED_REVISION, (
        "the contract does not hold: defaults['rust_cleanup_package_rev'] == PINNED_REVISION"
    )
    assert re.fullmatch(r"[0-9a-f]{40}", str(defaults["rust_cleanup_package_rev"])), (
        "the contract does not hold: re.fullmatch('[0-9a-f]{40}', str(defaults['rust_cleanup_package_rev'])"
    )


def test_copied_source_variable_is_retired() -> None:
    """No default, schema entry, task or README names the old source directory."""
    haystacks = {
        path.relative_to(ROLE).as_posix(): path.read_text(encoding="utf-8")
        for path in ROLE.rglob("*")
        if path.is_file() and path.suffix in {".yml", ".md", ".j2"}
    }

    offenders = [
        name for name, text in haystacks.items() if "rust_cleanup_source_dir" in text
    ]
    assert not offenders, f"the retired variable is still named in {offenders}"


def test_role_copies_nothing_from_this_repository() -> None:
    """No task reads the vendored package from the playbook tree."""
    strings = [
        text for task in iter_yaml_tasks(_tasks()) for text in leaf_strings(task)
    ]

    assert not [text for text in strings if "playbook_dir" in text], (
        "a task still reads from the playbook directory"
    )
    assert not [text for text in strings if "python/" + "rust_cleanup" in text], (
        "a task still names the vendored package"
    )
    assert "ansible.builtin.copy" not in {key for task in _tasks() for key in task}, (
        "the role must not copy package source to the host"
    )


def test_pin_is_validated_before_the_host_changes() -> None:
    """The first task is the pin assertion and it names the revision rule."""
    tasks = _tasks()

    assert _names(tasks)[0] == _ASSERT_TASK, (
        "the pin must be asserted before any task changes the host"
    )
    assert "ansible.builtin.assert" in tasks[0], (
        "the contract does not hold: 'ansible.builtin.assert' in tasks[0]"
    )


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
    """Every ``that`` clause holds for a commit and one fails for anything else."""
    guard = task_module(
        find_yaml_task(_tasks(), _ASSERT_TASK), "ansible.builtin.assert"
    )
    variables: dict[str, object] = {
        "rust_cleanup_package_rev": revision,
        "rust_cleanup_package_repository": REPOSITORY,
    }

    verdicts = [
        evaluate(clause, variables) for clause in typ.cast("list", guard["that"])
    ]

    assert all(verdict is True for verdict in verdicts) is accepted, (
        f"{revision!r} was judged {verdicts}"
    )


def test_pin_assertion_requires_a_repository() -> None:
    """An empty repository fails the assertion even with a valid revision."""
    guard = task_module(
        find_yaml_task(_tasks(), _ASSERT_TASK), "ansible.builtin.assert"
    )
    variables: dict[str, object] = {
        "rust_cleanup_package_rev": PINNED_REVISION,
        "rust_cleanup_package_repository": "",
    }

    verdicts = [
        evaluate(clause, variables) for clause in typ.cast("list", guard["that"])
    ]

    assert not all(verdict is True for verdict in verdicts), (
        "the contract does not hold: not all((verdict is True for verdict in verdicts))"
    )


def test_install_precedes_the_service_and_timer() -> None:
    """A failed install stops the run before any unit is written."""
    names = _names(_tasks())

    assert names.index(_INSTALL_TASK) < names.index(_SERVICE_TASK), (
        "the contract does not hold: names.index(_INSTALL_TASK) < names.index(_SERVICE_TASK)"
    )


def test_install_command_pins_the_commit_under_python_3_14() -> None:
    """The install names the Git requirement, the interpreter and the bin dir."""
    install = find_yaml_task(_tasks(), _INSTALL_TASK)
    argv = typ.cast(
        "list[str]", task_module(install, "ansible.builtin.command")["argv"]
    )

    assert argv[1:3] == ["tool", "install"], (
        "the contract does not hold: argv[1:3] == ['tool', 'install']"
    )
    assert argv[argv.index("--python") + 1] == "{{ rust_cleanup_python }}", (
        "the contract does not hold: argv[argv.index('--python') + 1] == '{{ rust_cleanup_python }}'"
    )
    assert argv[-1] == (
        "rust-cleanup @ git+{{ rust_cleanup_package_repository }}"
        "@{{ rust_cleanup_package_rev }}"
    ), (
        "the contract does not hold: argv[-1] == 'rust-cleanup @ git+{{ rust_cleanup_package_repository }}@"
    )
    assert "--force" in argv, "uv must replace the copied-source tool's links"
    assert install["when"] == "not rust_cleanup_install_is_current", (
        "the contract does not hold: install['when'] == 'not rust_cleanup_install_is_current'"
    )
    assert typ.cast("dict[str, str]", install["environment"])["UV_TOOL_BIN_DIR"] == (
        "{{ rust_cleanup_entrypoint | dirname }}"
    ), (
        "the contract does not hold: install['environment']['UV_TOOL_BIN_DIR'] == '{{ rust_cleanup_entrypoi"
    )
    assert load_yaml_mapping(ROLE / "vars/main.yml")["rust_cleanup_python"] == "3.14", (
        "the contract does not hold: load_yaml_mapping(ROLE / 'vars/main.yml')['rust_cleanup_python'] == '3"
    )


def test_check_mode_reports_the_install_without_running_it() -> None:
    """Check mode shows a change when an install is due and runs no uv."""
    report = find_yaml_task(
        _tasks(), "Report the pinned rust-cleanup install in check mode"
    )

    assert report["changed_when"] is True, (
        "the contract does not hold: report['changed_when'] is True"
    )
    assert "ansible_check_mode" in typ.cast("list[str]", report["when"]), (
        "the contract does not hold: 'ansible_check_mode' in typ.cast('list[str]', report['when'])"
    )
    assert "not rust_cleanup_install_is_current" in typ.cast(
        "list[str]", report["when"]
    ), (
        "the contract does not hold: 'not rust_cleanup_install_is_current' in typ.cast('list[str]', report["
    )


def test_current_install_changes_nothing() -> None:
    """A receipt at the pin, a matching link and an executable script is current."""
    assert _is_current(receipt=_receipt()) is True, (
        "the contract does not hold: _is_current(receipt=_receipt()) is True"
    )


@pytest.mark.parametrize(
    ("label", "receipt", "link_source", "is_executable"),
    [
        ("copied-source receipt", _COPIED_SOURCE_RECEIPT, TOOL_SCRIPT, True),
        ("no receipt", None, TOOL_SCRIPT, True),
        ("other revision", _receipt(rev="0" * 40), TOOL_SCRIPT, True),
        ("other interpreter", _receipt(python="3.12"), TOOL_SCRIPT, True),
        ("no entry point", _receipt(), None, True),
        ("link into another tool", _receipt(), "/elsewhere/bin/rust-cleanup", True),
        ("script not executable", _receipt(), TOOL_SCRIPT, False),
    ],
)
def test_anything_but_the_pinned_install_triggers_an_install(
    label: str, receipt: str | None, link_source: str | None, is_executable: bool
) -> None:
    """Each departure from the pinned install is judged not current."""
    verdict = _is_current(
        receipt=receipt, link_source=link_source, is_executable=is_executable
    )

    assert verdict is False, f"{label} was judged current"


def test_receipt_comes_from_the_read_only_info_module() -> None:
    """The receipt is read by ``uv_tool_receipt_info`` for the ``rust-cleanup`` tool."""
    read = find_yaml_task(_tasks(), "Read the installed rust-cleanup receipt")
    arguments = task_module(read, "df12.packaging.uv_tool_receipt_info")

    assert arguments["tools"] == ["rust-cleanup"], (
        "the contract does not hold: arguments['tools'] == ['rust-cleanup']"
    )


def test_copied_tree_is_removed_after_the_install() -> None:
    """The old staged tree goes only once the pinned install has succeeded."""
    tasks = _tasks()
    names = _names(tasks)
    removal = find_yaml_task(tasks, "Remove the copied rust-cleanup source tree")
    arguments = task_module(removal, "ansible.builtin.file")

    assert arguments == {
        "path": "{{ rust_cleanup_legacy_source_dir }}",
        "state": "absent",
    }, (
        "the contract does not hold: arguments == {'path': '{{ rust_cleanup_legacy_source_dir }}', 'state':"
    )
    assert names.index(_INSTALL_TASK) < names.index(str(removal["name"])), (
        "the contract does not hold: names.index(_INSTALL_TASK) < names.index(removal['name'])"
    )
    assert names.index(str(removal["name"])) < names.index(_SERVICE_TASK), (
        "the contract does not hold: names.index(removal['name']) < names.index(_SERVICE_TASK)"
    )
    legacy = load_yaml_mapping(ROLE / "vars/main.yml")["rust_cleanup_legacy_source_dir"]
    assert legacy == "{{ rust_cleanup_home }}/.local/src/rust-cleanup", (
        "the contract does not hold: legacy == '{{ rust_cleanup_home }}/.local/src/rust-cleanup'"
    )


def _names_a_collection(text: str) -> bool:
    """Return whether deployed text names a ``df12`` collection."""
    return re.search(r"\bdf12\.[a-z_]+", text) is not None


def test_deployed_files_name_no_collection() -> None:
    """A unit or template written to the host does not name a ``df12.*`` module."""
    templates = sorted((ROLE / "templates").iterdir())

    assert templates, "the role must still ship its unit templates"
    assert not [
        path.name
        for path in templates
        if _names_a_collection(path.read_text(encoding="utf-8"))
    ], (
        "the contract does not hold: not [path.name for path in templates if _names_a_collection(path.read_"
    )


def test_collection_scan_discriminates() -> None:
    """The scan above flags a planted collection reference and passes plain text."""
    assert _names_a_collection("ExecStart=df12.workstation.thing"), (
        "the contract does not hold: _names_a_collection('ExecStart=df12.workstation.thing')"
    )
    assert not _names_a_collection("ExecStart=/bin/sh -lc 'exec rust-cleanup'"), (
        "the contract does not hold: not _names_a_collection('ExecStart=/bin/sh -lc 'exec rust-cleanup'')"
    )
