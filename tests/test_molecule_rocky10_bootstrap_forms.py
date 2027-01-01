"""Loops, handlers and the other spellings that the bootstrap contract reads.

Ansible offers several ways to write a DNF task, and some run a task late or not
at all. Each case here is one of them. Which files and roles are examined is
covered by :mod:`test_molecule_rocky10_bootstrap_coverage`.
"""

from pathlib import Path

import pytest
from molecule_rocky10_bootstrap_contract import (
    BOOTSTRAP_ROLE,
    BOOTSTRAP_TASKS_FROM,
    bootstrap_contract_violations,
    discover_dnf_using_scenarios,
)
from molecule_scenario_builder import (
    BOOTSTRAP,
    INSTALL,
    PROBE,
    nested,
    play_of,
    write_role_file,
)

_PREPARE = "molecule/rocky10/prepare.yml"
_HANDLERS = f"  handlers:\n{nested(INSTALL)}"
_NOTIFY = f"{PROBE}  notify: Install\n"


@pytest.mark.parametrize(
    "loop", ["loop: []", "with_items: []", "with_dict: '{{ chosen }}'"]
)
def test_a_looped_bootstrap_is_refused(tmp_path: Path, loop: str) -> None:
    """An empty loop runs nothing, and its items may come from a variable."""
    write_role_file(tmp_path, "tasks/main.yml", INSTALL)
    path = write_role_file(tmp_path, _PREPARE, play_of(f"{BOOTSTRAP}  {loop}\n"))

    violations = bootstrap_contract_violations(path.parent)

    assert any("unconditional" in text for text in violations), violations


def test_a_bootstrap_whose_own_tasks_may_be_skipped_is_refused(tmp_path: Path) -> None:
    """``apply`` puts its condition on every task of the included role."""
    write_role_file(tmp_path, "tasks/main.yml", INSTALL)
    applied = f"{BOOTSTRAP}    apply: {{when: prepare_wants_repos}}\n"
    path = write_role_file(tmp_path, _PREPARE, play_of(applied))

    assert bootstrap_contract_violations(path.parent), (
        "the condition could skip them all"
    )


def test_a_condition_in_the_tasks_args_is_refused(tmp_path: Path) -> None:
    """Ansible merges a task's ``args`` into the options of its module."""
    write_role_file(tmp_path, "tasks/main.yml", INSTALL)
    applied = f"{BOOTSTRAP}  args: {{apply: {{when: false}}}}\n"
    path = write_role_file(tmp_path, _PREPARE, play_of(applied))

    assert bootstrap_contract_violations(path.parent), (
        "the condition could skip them all"
    )


_ROLE = f"name: {BOOTSTRAP_ROLE}, tasks_from: {BOOTSTRAP_TASKS_FROM}"


@pytest.mark.parametrize(
    "include",
    [
        f"ansible.builtin.include_role: {{{_ROLE}, apply: {{when: wanted}}}}",
        f"ansible.builtin.import_role: {{{_ROLE}}}",
        f"include_role: {{{_ROLE}.yml}}",
        f"include_role: name={BOOTSTRAP_ROLE} tasks_from={BOOTSTRAP_TASKS_FROM}",
    ],
    ids=["applied", "imported", "suffixed", "string"],
)
def test_an_invalid_bootstrap_is_reported_without_visible_dnf(
    tmp_path: Path, include: str
) -> None:
    """Naming the bootstrap selects the scenario; its form is then judged."""
    task = f"- name: Bootstrap Rocky repos\n  {include}\n"
    path = write_role_file(tmp_path, _PREPARE, play_of(task))

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "it must be examined"
    )
    assert bootstrap_contract_violations(path.parent), "the form must be refused"


_FORMS = {
    "yum": "yum: {name: acl}",
    "yum-builtin": "ansible.builtin.yum: {name: acl}",
    "dnf5": "ansible.builtin.dnf5: {name: acl}",
    "legacy": "ansible.legacy.package: {name: acl}",
    "action-string": "action: dnf name=acl state=present",
    "action-mapping": "action: {module: ansible.builtin.yum, name: acl}",
    "action-command": "action: command dnf -y install acl",
    "action-argv": "action: {module: command, argv: [dnf, makecache]}",
    "local-action": "local_action: package name=acl",
    "raw": "ansible.builtin.raw: dnf -y install acl",
    "late-in-a-shell-line": "ansible.builtin.shell: cd /tmp && dnf makecache",
    "shell-in-args": "ansible.builtin.shell: {}\n  args: {cmd: dnf makecache}",
    "version-five": "command: dnf5 makecache",
    "version-four": "command: dnf4 makecache",
    "version-three-path": "command: /usr/bin/dnf-3 makecache",
    "version-five-in-a-shell": "shell: dnf5 makecache",
    "full-path": "ansible.builtin.command: /usr/bin/dnf makecache",
    "launched": "ansible.builtin.command: timeout 60 dnf makecache",
    "launched-as-a-user": "ansible.builtin.command: runuser -u root -- dnf makecache",
    "launched-by-anything": "command: {argv: [systemd-run, --pipe, dnf, makecache]}",
    "launched-shell": "command: {argv: [/bin/bash, -c, dnf makecache]}",
    "templated-program": "command: '{{ launcher }} dnf makecache'",
}


@pytest.mark.parametrize("form", _FORMS.values(), ids=_FORMS)
def test_every_spelling_of_a_dnf_task_is_found(tmp_path: Path, form: str) -> None:
    """Each form reaches DNF, in the scenario and in the role alike."""
    task = f"- name: Install\n  {form}\n"
    path = write_role_file(tmp_path, _PREPARE, play_of(task, BOOTSTRAP))

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "the task must be read"
    )
    assert bootstrap_contract_violations(path.parent), "the bootstrap comes too late"

    path.write_text(play_of(BOOTSTRAP, task), encoding="utf-8")

    assert not bootstrap_contract_violations(path.parent), "the bootstrap comes first"


@pytest.mark.parametrize(
    "form",
    [
        "ansible.builtin.command: {argv: [rpm, -q, dnf]}",
        "ansible.builtin.command: rpm -q dnf",
        "ansible.builtin.command: {cmd: rpm -q dnf}",
        "ansible.builtin.command: pgrep -x dnf",
        "ansible.builtin.command: /usr/bin/which dnf",
        "ansible.builtin.command: {}",
        "ansible.builtin.command: /opt/dnf/status",
        "ansible.builtin.command: rpm -q dnf5",
        "ansible.builtin.command: systemctl stop dnf5daemon-server",
    ],
)
def test_a_command_given_the_name_as_data_is_left_alone(
    tmp_path: Path, form: str
) -> None:
    """These programs look a name up, and run nothing by it."""
    write_role_file(tmp_path, _PREPARE, play_of(f"- name: Query\n  {form}\n"))

    assert not discover_dnf_using_scenarios(tmp_path), "nothing here runs DNF"


@pytest.mark.parametrize("form", ["action: ping", "action: {module: ping}", "action:"])
def test_an_action_that_is_not_dnf_is_left_alone(tmp_path: Path, form: str) -> None:
    """Only the module that ``action`` names decides."""
    task = f"- name: dnf\n  {form}\n"
    write_role_file(tmp_path, _PREPARE, play_of(task))

    assert not discover_dnf_using_scenarios(tmp_path), "nothing here runs DNF"


@pytest.mark.parametrize("section", ["pre_tasks", "tasks"])
def test_a_handler_may_run_before_a_later_bootstrap(
    tmp_path: Path, section: str
) -> None:
    """Handlers run at the end of a section, or when a task flushes them."""
    first = f"  {section}:\n{nested(_NOTIFY)}"
    later = play_of(BOOTSTRAP) if section == "pre_tasks" else play_of(_NOTIFY)
    play = later + (first if section == "pre_tasks" else nested(BOOTSTRAP))
    path = write_role_file(tmp_path, _PREPARE, play + _HANDLERS)

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "handlers must be read"
    )
    assert bootstrap_contract_violations(path.parent), "the handler could run first"


def test_a_handler_runs_after_a_bootstrap_that_opens_the_play(tmp_path: Path) -> None:
    """No handler of a play can run before the play's first task."""
    path = write_role_file(tmp_path, _PREPARE, play_of(BOOTSTRAP, _NOTIFY) + _HANDLERS)

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "handlers must be read"
    )
    assert not bootstrap_contract_violations(path.parent), "the bootstrap comes first"


def test_a_bootstrap_in_a_handler_does_not_count(tmp_path: Path) -> None:
    """A handler runs only when it is notified."""
    write_role_file(tmp_path, "tasks/main.yml", INSTALL)
    play = f"{play_of(PROBE)}  handlers:\n{nested(BOOTSTRAP)}"
    path = write_role_file(tmp_path, _PREPARE, play)

    assert bootstrap_contract_violations(path.parent), "the bootstrap might never run"


def test_a_handler_of_the_role_is_read(tmp_path: Path) -> None:
    """DNF only in the role's ``handlers`` directory selects its scenario."""
    write_role_file(tmp_path, "handlers/main.yml", INSTALL)
    path = write_role_file(tmp_path, _PREPARE, play_of(PROBE))

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "handlers must be read"
    )
