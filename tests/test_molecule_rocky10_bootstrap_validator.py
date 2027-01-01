"""Validator contracts for the shared Rocky 10 repository bootstrap.

These tests drive :mod:`molecule_rocky10_bootstrap_contract` against
synthetic fixture trees under ``tmp_path``, so the validator's accept and
reject decisions are pinned without touching a repository fixture. The
contract applied to the real fixtures lives in
:mod:`test_molecule_rocky10_repo_bootstrap`.
"""

from pathlib import Path

import pytest
from molecule_playbook_tasks import play_tasks, play_tasks_with_guards
from molecule_rocky10_bootstrap_contract import (
    BOOTSTRAP_ROLE,
    BOOTSTRAP_TASK_NAME,
    BOOTSTRAP_TASKS_FROM,
    bootstrap_contract_violations,
    discover_dnf_using_fixtures,
)


def _write_fixture(root: Path, relative: str, body: str) -> Path:
    """Create a prepare playbook inside a temporary discovery tree."""
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


_BOOTSTRAP_INCLUDE = f"""\
    - name: {BOOTSTRAP_TASK_NAME}
      ansible.builtin.include_role:
        name: {BOOTSTRAP_ROLE}
        tasks_from: {BOOTSTRAP_TASKS_FROM}
"""

_DNF_TASK = """\
    - name: Install a package
      ansible.builtin.dnf:
        name: python3
        state: present
"""


def _prepare_playbook(*task_blocks: str) -> str:
    """Return a minimal prepare playbook built from task blocks."""
    return "---\n- name: Prepare\n  hosts: all\n\n  tasks:\n" + "".join(task_blocks)


def test_discovery_rejects_a_new_dnf_fixture_without_the_bootstrap(
    tmp_path: Path,
) -> None:
    """A newly added DNF fixture missing the shared include fails validation."""
    _write_fixture(
        tmp_path,
        "ansible/roles/newcomer/molecule/rocky10/prepare.yml",
        _prepare_playbook(_DNF_TASK),
    )

    discovered = discover_dnf_using_fixtures(tmp_path)

    assert [path.name for path in discovered] == ["prepare.yml"], (
        "the new DNF-using fixture must be discovered automatically"
    )
    assert bootstrap_contract_violations(discovered[0]), (
        "a DNF fixture without the shared bootstrap include must fail validation"
    )


def test_discovery_rejects_a_bootstrap_ordered_after_dnf(tmp_path: Path) -> None:
    """A fixture bootstrapping after its first DNF transaction fails validation."""
    path = _write_fixture(
        tmp_path,
        "ansible/roles/late/molecule/rocky10/prepare.yml",
        _prepare_playbook(_DNF_TASK, _BOOTSTRAP_INCLUDE),
    )

    assert bootstrap_contract_violations(path), (
        "the bootstrap include must precede the first DNF transaction"
    )


def test_discovery_accepts_a_correctly_ordered_fixture(tmp_path: Path) -> None:
    """The synthetic positive control proves the validator can pass."""
    path = _write_fixture(
        tmp_path,
        "ansible/roles/correct/molecule/rocky10/prepare.yml",
        _prepare_playbook(_BOOTSTRAP_INCLUDE, _DNF_TASK),
    )

    assert not bootstrap_contract_violations(path), (
        "a correctly ordered fixture must satisfy the contract"
    )


_NESTED_DNF_TASK = """\
        - name: Install a package
          ansible.builtin.dnf:
            name: python3
            state: present
"""

_NESTED_PROBE_TASK = """\
        - name: Probe
          ansible.builtin.command: /bin/true
"""


def _guarded_playbook(section: str) -> str:
    """Return a playbook whose DNF task hides in a block's *section*.

    Parameters
    ----------
    section
        Nested section to hide the DNF task in: ``block``, ``rescue``, or
        ``always``. ``rescue`` and ``always`` are paired with a probe task in
        the block, because Ansible rejects them without one.

    Returns
    -------
    str
        A complete single-play prepare playbook with no bootstrap include.
    """
    body = "    - name: Guarded install\n      block:\n"
    if section == "block":
        return _prepare_playbook(body + _NESTED_DNF_TASK)
    body += _NESTED_PROBE_TASK + f"      {section}:\n" + _NESTED_DNF_TASK
    return _prepare_playbook(body)


def _assert_nested_dnf_is_caught(section: str, tmp_path: Path) -> None:
    """Assert a DNF task hidden in a block's *section* is discovered and rejected.

    Parameters
    ----------
    section
        Nested section hiding the DNF task: ``block``, ``rescue``, or
        ``always``.
    tmp_path
        Temporary directory standing in for the repository root.
    """
    path = _write_fixture(
        tmp_path,
        f"ansible/roles/{section}-nested/molecule/rocky10/prepare.yml",
        _guarded_playbook(section),
    )

    assert discover_dnf_using_fixtures(tmp_path) == [path], (
        f"a DNF task in a {section} section must still select the fixture"
    )
    assert bootstrap_contract_violations(path), (
        f"{section} nesting must not evade the bootstrap requirement"
    )


def test_discovery_detects_dnf_nested_in_a_block(tmp_path: Path) -> None:
    """DNF hidden inside a block is still discovered and ordered."""
    _assert_nested_dnf_is_caught("block", tmp_path)


@pytest.mark.parametrize("section", ["rescue", "always"])
def test_discovery_detects_dnf_nested_in_rescue_and_always(
    section: str, tmp_path: Path
) -> None:
    """DNF hidden in a block's rescue or always section is still discovered."""
    _assert_nested_dnf_is_caught(section, tmp_path)


_PLAY_HEADER = "---\n- name: Prepare\n  hosts: all\n\n  tasks:"


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(f"{_PLAY_HEADER} not-a-list\n", id="tasks-not-a-list"),
        pytest.param(
            f"{_PLAY_HEADER}\n    - a bare string\n    - 42\n    - null\n",
            id="non-mapping-entries",
        ),
        pytest.param("just-a-scalar-document\n", id="document-not-a-list"),
    ],
)
def test_play_tasks_ignores_malformed_task_input(body: str, tmp_path: Path) -> None:
    """Malformed task input degrades to no tasks rather than raising."""
    path = _write_fixture(
        tmp_path, "ansible/roles/malformed/molecule/rocky10/prepare.yml", body
    )

    tasks = play_tasks(path)
    discovered = discover_dnf_using_fixtures(tmp_path)

    assert not tasks, f"malformed task input must yield no tasks, got {tasks!r}"
    assert not discovered, (
        "malformed task input must not select the fixture as DNF-using, got "
        f"{discovered!r}"
    )


def test_play_tasks_keeps_valid_siblings_of_non_mapping_entries(
    tmp_path: Path,
) -> None:
    """Skipping a non-mapping entry must not drop its valid siblings."""
    path = _write_fixture(
        tmp_path,
        "ansible/roles/mixed/molecule/rocky10/prepare.yml",
        f"{_PLAY_HEADER}\n    - a bare string\n" + _DNF_TASK,
    )

    assert [task.get("name") for task in play_tasks(path)] == ["Install a package"], (
        "the valid sibling task must survive a skipped non-mapping entry"
    )
    assert discover_dnf_using_fixtures(tmp_path) == [path], (
        "a fixture mixing malformed and DNF tasks must still be selected"
    )


_INDENTED_BOOTSTRAP = f"""\
        - name: {BOOTSTRAP_TASK_NAME}
          ansible.builtin.include_role:
            name: {BOOTSTRAP_ROLE}
            tasks_from: {BOOTSTRAP_TASKS_FROM}
"""


@pytest.mark.parametrize("section", ["rescue", "always"])
def test_bootstrap_inside_a_block_does_not_guard_a_nested_dnf(
    section: str, tmp_path: Path
) -> None:
    """A bootstrap sharing a block with the DNF task is not a guarantee.

    Ansible can enter the block and fail before reaching the bootstrap task,
    then run ``rescue``; ``always`` runs whatever happened. Only a bootstrap
    declared before the whole construct is certain to have run first.
    """
    path = _write_fixture(
        tmp_path,
        f"ansible/roles/{section}-inner/molecule/rocky10/prepare.yml",
        _prepare_playbook(
            "    - name: Guarded install\n      block:\n"
            + _INDENTED_BOOTSTRAP
            + f"      {section}:\n"
            + _NESTED_DNF_TASK
        ),
    )

    assert bootstrap_contract_violations(path), (
        f"a bootstrap inside the block cannot guard a DNF task in {section}"
    )


@pytest.mark.parametrize("section", ["block", "rescue", "always"])
def test_bootstrap_before_the_block_guards_a_nested_dnf(
    section: str, tmp_path: Path
) -> None:
    """A bootstrap declared before the construct guards every nested path."""
    body = "    - name: Guarded install\n      block:\n"
    body += (
        _NESTED_DNF_TASK
        if section == "block"
        else _NESTED_PROBE_TASK + f"      {section}:\n" + _NESTED_DNF_TASK
    )
    path = _write_fixture(
        tmp_path,
        f"ansible/roles/{section}-outer/molecule/rocky10/prepare.yml",
        _prepare_playbook(_BOOTSTRAP_INCLUDE + body),
    )

    assert not bootstrap_contract_violations(path), (
        f"a bootstrap before the block must guard a DNF task in {section}"
    )


_TWO_LEAF_BLOCK = """\
    - name: Guarded pair
      block:
        - name: First leaf
          ansible.builtin.command: /bin/true
        - name: Second leaf
          ansible.builtin.command: /bin/true
"""

_SINGLE_TOP_LEVEL = """\
    - name: Later task
      ansible.builtin.command: /bin/true
"""


def test_block_leaves_share_their_enclosing_guard_index(tmp_path: Path) -> None:
    """Every leaf of one top-level block is guarded by the block's start."""
    path = _write_fixture(
        tmp_path,
        "ansible/roles/guards/molecule/rocky10/prepare.yml",
        _prepare_playbook(_TWO_LEAF_BLOCK),
    )

    guarded = play_tasks_with_guards(path)

    names = [task.get("name") for task, _guard in guarded]
    guards = [guard for _task, guard in guarded]
    assert names == ["First leaf", "Second leaf"], (
        f"the block's leaves must flatten in lexical order, got {names!r}"
    )
    assert guards == [0, 0], (
        f"both leaves are guarded by the enclosing task's start, got {guards!r}"
    )


def test_a_later_top_level_task_starts_a_new_guard_index(tmp_path: Path) -> None:
    """A following top-level task guards itself, after the prior leaves."""
    path = _write_fixture(
        tmp_path,
        "ansible/roles/sequence/molecule/rocky10/prepare.yml",
        _prepare_playbook(_TWO_LEAF_BLOCK, _SINGLE_TOP_LEVEL),
    )

    guards = [guard for _task, guard in play_tasks_with_guards(path)]

    assert guards == [0, 0, 2], (
        "the later top-level task must take the next index after the block's "
        f"leaves, got {guards!r}"
    )


def test_guards_are_empty_for_a_non_list_document(tmp_path: Path) -> None:
    """A scalar document yields no guarded tasks rather than raising."""
    path = _write_fixture(
        tmp_path,
        "ansible/roles/scalar/molecule/rocky10/prepare.yml",
        "just-a-scalar-document\n",
    )

    guarded = play_tasks_with_guards(path)

    assert not guarded, (
        f"a non-list document must yield no guarded tasks, got {guarded!r}"
    )


def test_guards_skip_non_mapping_plays_and_tasks(tmp_path: Path) -> None:
    """Non-mapping plays and tasks are discarded, keeping valid siblings."""
    path = _write_fixture(
        tmp_path,
        "ansible/roles/mixed/molecule/rocky10/prepare.yml",
        "---\n- a bare play\n- name: Prepare\n  hosts: all\n\n  tasks:\n"
        "    - a bare task\n" + _SINGLE_TOP_LEVEL,
    )

    guarded = play_tasks_with_guards(path)

    assert [task.get("name") for task, _guard in guarded] == ["Later task"], (
        "only the valid task survives a bare play and a bare task entry"
    )
    assert [guard for _task, guard in guarded] == [0], (
        "the surviving task takes the first guard index"
    )
