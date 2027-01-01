"""Which Rocky 10 scenarios the repository bootstrap contract reaches.

Each case is a scenario that DNF reaches by a route other than a task in
``molecule/rocky10/prepare.yml``: a differently named scenario, an imported
playbook, an included task file, a command, or the role under test. Others show
a bootstrap that might not run. The ordering rules are covered by
:mod:`test_molecule_rocky10_bootstrap_validator`, and loops, handlers and other
spellings of a DNF task by :mod:`test_molecule_rocky10_bootstrap_forms`.
"""

from pathlib import Path

import pytest
from molecule_playbook_tasks import play_tasks, role_tasks
from molecule_rocky10_bootstrap_contract import (
    BOOTSTRAP_TASK_NAME,
    bootstrap_contract_violations,
    discover_dnf_using_scenarios,
    prepare_file,
)
from molecule_scenario_builder import (
    BOOTSTRAP,
    INSTALL,
    PROBE,
    nested,
    play_of,
    write_role_file,
)


def _import(path: str, key: str = "ansible.builtin.import_playbook") -> str:
    """Return a playbook import, written with the module name ``key``."""
    return f"- name: Import\n  {key}: {path}\n"


def test_a_scenario_with_a_suffix_is_examined(tmp_path: Path) -> None:
    """A ``rocky10-*`` scenario cannot run DNF without the bootstrap."""
    path = write_role_file(
        tmp_path, "molecule/rocky10-daemon/prepare.yml", play_of(INSTALL)
    )

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "it must be discovered"
    )
    assert bootstrap_contract_violations(path.parent), (
        "the missing bootstrap must be reported"
    )


@pytest.mark.parametrize("key", ["ansible.builtin.import_playbook", "import_playbook"])
def test_an_imported_install_needs_the_bootstrap(tmp_path: Path, key: str) -> None:
    """DNF behind an import is found, and the missing bootstrap reported."""
    write_role_file(tmp_path, "molecule/shared/prepare.yml", play_of(INSTALL))
    path = write_role_file(
        tmp_path, "molecule/rocky10/prepare.yml", _import("../shared/prepare.yml", key)
    )

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "the import must be read"
    )
    assert bootstrap_contract_violations(path.parent), (
        "the missing bootstrap must be reported"
    )


@pytest.mark.parametrize("bootstrap_first", [True, False])
def test_an_imported_bootstrap_counts_where_it_is_imported(
    tmp_path: Path, *, bootstrap_first: bool
) -> None:
    """An imported bootstrap guards what follows the import, and nothing before."""
    write_role_file(tmp_path, "molecule/shared/prepare.yml", play_of(BOOTSTRAP))
    parts = [_import("../shared/prepare.yml"), play_of(INSTALL)]
    path = write_role_file(
        tmp_path,
        "molecule/rocky10/prepare.yml",
        "".join(parts if bootstrap_first else reversed(parts)),
    )

    violations = bootstrap_contract_violations(path.parent)

    assert bool(violations) is not bootstrap_first, violations


@pytest.mark.parametrize(
    "module", ["ansible.builtin.dnf", "ansible.builtin.package", "dnf", "package"]
)
def test_a_role_that_runs_dnf_needs_the_bootstrap(tmp_path: Path, module: str) -> None:
    """DNF only in the role, in any task file and nested, selects its scenario."""
    write_role_file(
        tmp_path,
        "tasks/nested/install.yml",
        "- name: Install\n  block:\n"
        f"    - name: Inner\n      {module}: {{name: acl}}\n",
    )
    path = write_role_file(tmp_path, "molecule/rocky10/prepare.yml", play_of(PROBE))

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "the role must be read"
    )
    assert bootstrap_contract_violations(path.parent), (
        "the missing bootstrap must be reported"
    )

    path.write_text(play_of(PROBE, BOOTSTRAP), encoding="utf-8")

    assert not bootstrap_contract_violations(path.parent), (
        "the bootstrap anywhere in prepare runs before the role"
    )


def test_a_scenario_without_dnf_is_left_alone(tmp_path: Path) -> None:
    """Neither the playbook, its import nor the role runs DNF."""
    write_role_file(tmp_path, "tasks/main.yml", PROBE)
    write_role_file(tmp_path, "molecule/shared/prepare.yml", play_of(PROBE))
    write_role_file(
        tmp_path, "molecule/rocky10/prepare.yml", _import("../shared/prepare.yml")
    )

    assert not discover_dnf_using_scenarios(tmp_path), "no scenario here runs DNF"


def test_plays_keep_their_order_around_an_import(tmp_path: Path) -> None:
    """An import's tasks take the place of the import."""
    write_role_file(tmp_path, "molecule/shared/prepare.yml", play_of(INSTALL))
    path = write_role_file(
        tmp_path,
        "molecule/rocky10/prepare.yml",
        play_of(PROBE) + _import("../shared/prepare.yml") + play_of(BOOTSTRAP),
    )

    assert [task["name"] for task in play_tasks(path)] == [
        "Probe",
        "Install",
        BOOTSTRAP_TASK_NAME,
    ], "tasks must be listed in the order Ansible runs them"


def test_a_role_without_tasks_has_none(tmp_path: Path) -> None:
    """A role directory with no ``tasks`` yields an empty list."""
    assert not role_tasks(tmp_path), "a missing directory holds no tasks"


_UNCERTAIN = {
    "rescue": f"- name: Try\n  block:\n{nested(PROBE)}  rescue:\n{nested(BOOTSTRAP)}",
    "always": f"- name: Try\n  block:\n{nested(PROBE)}  always:\n{nested(BOOTSTRAP)}",
    "block": f"- name: Try\n  block:\n{nested(PROBE + BOOTSTRAP)}",
    "condition": f"{BOOTSTRAP}  when: prepare_wants_repos\n",
    "never-tag": f"{BOOTSTRAP}  tags: never\n",
    "never-among-tags": f"{BOOTSTRAP}  tags: [repos, never]\n",
    "never-in-a-string": f"{BOOTSTRAP}  tags: repos, never\n",
    "notest": f"{BOOTSTRAP}  tags: [notest]\n",
    "molecule-notest": f"{BOOTSTRAP}  tags: repos, molecule-notest\n",
}


@pytest.mark.parametrize("bootstrap", _UNCERTAIN.values(), ids=_UNCERTAIN)
def test_a_bootstrap_that_might_not_run_is_refused(
    tmp_path: Path, bootstrap: str
) -> None:
    """Coming first is not enough: nothing may be able to skip the bootstrap."""
    write_role_file(tmp_path, "tasks/main.yml", INSTALL)
    path = write_role_file(tmp_path, "molecule/rocky10/prepare.yml", play_of(bootstrap))

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], "the role runs DNF"
    violations = bootstrap_contract_violations(path.parent)
    assert any("unconditional" in text for text in violations), violations


@pytest.mark.parametrize(
    "skip", ["when: prepare_wants_repos", "tags: never", "tags: notest"]
)
def test_a_bootstrap_behind_a_skippable_import_is_refused(
    tmp_path: Path, skip: str
) -> None:
    """A condition or tag on the import decides whether the bootstrap runs."""
    write_role_file(tmp_path, "tasks/main.yml", INSTALL)
    write_role_file(tmp_path, "molecule/shared/prepare.yml", play_of(BOOTSTRAP))
    path = write_role_file(
        tmp_path,
        "molecule/rocky10/prepare.yml",
        f"{_import('../shared/prepare.yml')}  {skip}\n",
    )

    violations = bootstrap_contract_violations(path.parent)
    assert any("unconditional" in text for text in violations), violations


@pytest.mark.parametrize("tag", ["never", "molecule-notest"])
def test_a_bootstrap_in_a_play_that_is_skipped_is_refused(
    tmp_path: Path, tag: str
) -> None:
    """Every task of a play has the play's tags."""
    write_role_file(tmp_path, "tasks/main.yml", INSTALL)
    play = play_of(BOOTSTRAP).replace("  tasks:\n", f"  tags: [{tag}]\n  tasks:\n")
    path = write_role_file(tmp_path, "molecule/rocky10/prepare.yml", play)

    violations = bootstrap_contract_violations(path.parent)
    assert any("unconditional" in text for text in violations), violations


def test_a_tag_that_skips_nothing_is_allowed(tmp_path: Path) -> None:
    """Ansible runs a task with any other tag by default."""
    write_role_file(tmp_path, "tasks/main.yml", INSTALL)
    tagged = f"{BOOTSTRAP}  tags: [repos, nevermore]\n"
    path = write_role_file(tmp_path, "molecule/rocky10/prepare.yml", play_of(tagged))

    assert not bootstrap_contract_violations(path.parent), "neither tag skips a task"


@pytest.mark.parametrize("section", ["tasks", "pre_tasks"])
@pytest.mark.parametrize("role", ["sample", "{role: sample}", "'{{ chosen }}'"])
def test_a_role_listed_in_a_play_runs_before_its_tasks(
    tmp_path: Path, role: str, section: str
) -> None:
    """Ansible runs ``roles`` after ``pre_tasks`` and before ``tasks``."""
    write_role_file(tmp_path, "tasks/main.yml", INSTALL)
    play = play_of(BOOTSTRAP).replace("  tasks:\n", f"  {section}:\n")
    path = write_role_file(
        tmp_path, "molecule/rocky10/prepare.yml", f"{play}  roles:\n    - {role}\n"
    )

    violations = bootstrap_contract_violations(path.parent)

    assert bool(violations) is (section == "tasks"), violations


@pytest.mark.parametrize(
    "key", ["ansible.builtin.include_role", "ansible.builtin.import_role"]
)
def test_a_role_included_before_the_bootstrap_is_refused(
    tmp_path: Path, key: str
) -> None:
    """What a role runs is not followed, so none may come first."""
    write_role_file(tmp_path, "tasks/main.yml", INSTALL)
    include = f"- name: Other\n  {key}: {{name: other}}\n"
    path = write_role_file(
        tmp_path, "molecule/rocky10/prepare.yml", play_of(include, BOOTSTRAP)
    )

    assert bootstrap_contract_violations(path.parent), "the role could run DNF"

    path.write_text(play_of(BOOTSTRAP, include), encoding="utf-8")

    assert not bootstrap_contract_violations(path.parent), "the bootstrap comes first"


def test_a_scenario_without_a_prepare_playbook_is_examined(tmp_path: Path) -> None:
    """A scenario whose role runs DNF needs a ``prepare.yml`` to bootstrap in."""
    write_role_file(tmp_path, "tasks/main.yml", INSTALL)
    scenario = write_role_file(
        tmp_path, "molecule/rocky10/molecule.yml", "driver: {}\n"
    ).parent

    assert discover_dnf_using_scenarios(tmp_path) == [scenario], "it must be found"
    assert prepare_file(scenario) is None, "its absence must be explicit"
    assert bootstrap_contract_violations(scenario) == [
        "must have a prepare.yml that includes the bootstrap"
    ], "the missing file must be reported as such"


def test_an_empty_directory_is_not_a_scenario(tmp_path: Path) -> None:
    """A directory left behind by another branch holds nothing to examine."""
    write_role_file(tmp_path, "tasks/main.yml", INSTALL)
    (tmp_path / "ansible/roles/sample/molecule/rocky10").mkdir(parents=True)

    assert not discover_dnf_using_scenarios(tmp_path), "no scenario is defined there"


_COMMANDS = {
    "argv": "ansible.builtin.command: {argv: [dnf, -y, install, acl]}",
    "args": "ansible.builtin.command:\nargs: {argv: [/usr/bin/dnf, makecache]}",
    "string": "ansible.builtin.command: dnf -y install acl",
    "cmd": "ansible.builtin.command: {cmd: yum -y install acl}",
    "bin-path": "ansible.builtin.command: /bin/dnf -y install acl",
    "shell": "shell: set -e; /usr/bin/dnf -y install acl",
}


@pytest.mark.parametrize("call", _COMMANDS.values(), ids=_COMMANDS)
def test_dnf_run_as_a_command_is_found(tmp_path: Path, call: str) -> None:
    """A command reaches the same repositories as the module."""
    install = "- name: Install\n" + "".join(f"  {line}\n" for line in call.splitlines())
    path = write_role_file(tmp_path, "molecule/rocky10/prepare.yml", play_of(install))

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "the command must be read"
    )


@pytest.mark.parametrize(
    "command",
    [
        "cat /etc/dnf/dnf.conf",
        "rpm -q dnf-plugins-core",
        "ls /etc/yum.repos.d",
        "/opt/bin/dnf --version",
    ],
)
def test_a_path_or_package_named_after_dnf_is_not_a_run(
    tmp_path: Path, command: str
) -> None:
    """Only the program's own name counts."""
    probe = f"- name: Look\n  ansible.builtin.command: {command}\n"
    write_role_file(tmp_path, "molecule/rocky10/prepare.yml", play_of(probe))

    assert not discover_dnf_using_scenarios(tmp_path), "nothing here runs DNF"


@pytest.mark.parametrize("key", ["ansible.builtin.include_tasks", "import_tasks"])
@pytest.mark.parametrize("value", ["tasks/outer.yml", "{file: tasks/outer.yml}"])
def test_an_included_task_file_is_read(tmp_path: Path, key: str, value: str) -> None:
    """DNF two includes away is found, and ordered where the include stands."""
    write_role_file(tmp_path, "molecule/rocky10/tasks/inner.yml", INSTALL)
    write_role_file(
        tmp_path,
        "molecule/rocky10/tasks/outer.yml",
        "- name: Inner\n  ansible.builtin.include_tasks: inner.yml\n",
    )
    include = f"- name: Outer\n  {key}: {value}\n"
    path = write_role_file(
        tmp_path, "molecule/rocky10/prepare.yml", play_of(include, BOOTSTRAP)
    )

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "the includes must be read"
    )
    assert bootstrap_contract_violations(path.parent), "the bootstrap comes too late"

    path.write_text(play_of(BOOTSTRAP, include), encoding="utf-8")

    assert not bootstrap_contract_violations(path.parent), "the bootstrap comes first"


def test_an_include_that_reaches_itself_is_read_once(tmp_path: Path) -> None:
    """A task file that includes itself under a condition does not hang."""
    loop = "- name: Again\n  ansible.builtin.include_tasks: loop.yml\n"
    write_role_file(tmp_path, "molecule/rocky10/loop.yml", loop + INSTALL)
    path = write_role_file(tmp_path, "molecule/rocky10/prepare.yml", play_of(loop))

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "the install must be found"
    )


@pytest.mark.parametrize("target", ["'{{ chosen }}.yml'", "absent.yml"])
def test_an_include_that_names_no_known_file_is_kept(
    tmp_path: Path, target: str
) -> None:
    """A file known only at run time cannot be read, and is no error."""
    include = f"- name: Later\n  ansible.builtin.include_tasks: {target}\n"
    path = write_role_file(tmp_path, "molecule/rocky10/prepare.yml", play_of(include))

    assert [task["name"] for task in play_tasks(path)] == ["Later"], (
        "the include itself must be listed"
    )


def test_post_tasks_are_read_last(tmp_path: Path) -> None:
    """``post_tasks`` run after ``tasks``, wherever the play declares them."""
    play = play_of(BOOTSTRAP).replace(
        "  tasks:\n", f"  post_tasks:\n{nested(INSTALL)}  tasks:\n"
    )
    path = write_role_file(tmp_path, "molecule/rocky10/prepare.yml", play)

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "post_tasks must be read"
    )
    assert not bootstrap_contract_violations(path.parent), "tasks run before post_tasks"


@pytest.mark.parametrize("playbook", ["converge.yml", "side_effect.yml", "verify.yml"])
def test_a_later_playbook_of_the_scenario_is_read(
    tmp_path: Path, playbook: str
) -> None:
    """DNF after prepare still needs the bootstrap that prepare runs."""
    write_role_file(tmp_path, f"molecule/rocky10/{playbook}", play_of(INSTALL))
    path = write_role_file(tmp_path, "molecule/rocky10/prepare.yml", play_of(PROBE))

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "the playbook must be read"
    )


def test_a_role_task_file_may_end_in_yaml(tmp_path: Path) -> None:
    """Ansible accepts both extensions, so both are read."""
    write_role_file(tmp_path, "tasks/install.yaml", INSTALL)
    path = write_role_file(tmp_path, "molecule/rocky10/prepare.yml", play_of(PROBE))

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "the role must be read"
    )
