"""Contract tests for the Lody mount guard.

``lody_daemon.yml`` writes a drop-in that makes ``lody-daemon.service`` depend
on the bind mount over ``~/.lody``. These tests pin the directives, the literal
unit name the dependency needs, and the conditions under which the guard is
installed and removed. They also pin where the storage play sits in
``site.yml`` and how a dry run ends when the identities it needs do not exist
yet. The plan and refusal contract, including the symlink refusal that protects
every plan, lives beside this module in ``test_agent_tools_lody_storage.py``.
"""

import typing as typ
from pathlib import Path

from conftest import REPO_ROOT
from lody_storage_task_utils import (
    block_task as _block_task,
)
from test_agent_tools_service_utils import (
    AgentToolsRoleRunConfig,
    run_agent_tools_role,
)
from test_yaml_task_utils import (
    find_yaml_task,
    load_yaml_tasks,
    task_module,
)

LODY_DAEMON_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/lody_daemon.yml"
)
GUARD_DROPIN = Path(
    ".config/systemd/user/lody-daemon.service.d/zz-agent-tools-storage.conf"
)
GUARD_DIRECTIVES = ("RequiresMountsFor=%h/.lody", "AssertPathIsMountPoint=%h/.lody")
MOUNT_UNIT_TASK = "Derive the escaped name of the owner's Lody mount unit"


def systemd_mount_unit(path: Path) -> str:
    """Return the unit name systemd generates for a mount point.

    Parameters
    ----------
    path : Path
        Absolute mount point, such as the owner's ``~/.lody``.

    Returns
    -------
    str
        The escaped ``.mount`` unit name, derived independently of the role so
        the test cannot agree with it by construction.

    Examples
    --------
    >>> systemd_mount_unit(Path("/home/ann/.lody"))
    'home-ann-.lody.mount'
    """
    escaped = []
    for character in str(path).strip("/"):
        if character == "/":
            escaped.append("-")
        elif character.isalnum() or character in ":_.":
            escaped.append(character)
        else:
            escaped.append(f"\\x{ord(character):02x}")
    return "".join(escaped) + ".mount"


def _converge_lody(tmp_path: Path, home_dir: Path, *, is_shared: bool) -> None:
    """Apply the Lody entry point with shared storage on or off."""
    result = run_agent_tools_role(
        AgentToolsRoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            role_tasks_from="lody_daemon.yml",
            lody_enabled=True,
            include_auth_token=True,
            extra_variables=(("agent_tools_lody_shared_storage_enabled", is_shared),),
        )
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_shared_storage_installs_the_mount_guard(tmp_path: Path) -> None:
    """With shared storage, Lody must refuse to start without its bind mount.

    Without the guard, a missing mount would let Lody write a second, empty
    data directory under the mount point and lose sight of every session.
    """
    home_dir = tmp_path / "home"
    _converge_lody(tmp_path / "run", home_dir, is_shared=True)

    lines = (home_dir / GUARD_DROPIN).read_text(encoding="utf-8").splitlines()
    assert "[Unit]" in lines, lines
    for directive in GUARD_DIRECTIVES:
        assert directive in lines, f"the Lody guard must set {directive}"
    mount_unit = systemd_mount_unit(home_dir / ".lody")
    assert f"BindsTo={mount_unit}" in lines, (
        f"a running daemon must stop when {mount_unit} goes away; got {lines!r}"
    )
    assert f"After={mount_unit}" in lines, (
        "the binding needs an ordering so the daemon cannot start mid-activation"
    )


def test_disabling_shared_storage_removes_the_mount_guard(tmp_path: Path) -> None:
    """Without shared storage there is no mount, so the guard must go."""
    home_dir = tmp_path / "home"
    _converge_lody(tmp_path / "shared", home_dir, is_shared=True)
    _converge_lody(tmp_path / "unshared", home_dir, is_shared=False)

    assert not (home_dir / GUARD_DROPIN).exists(), (
        "a stale guard would stop Lody starting on a host without the mount"
    )


def test_the_guard_derives_the_mount_unit_from_the_owner_home() -> None:
    """The binding must name the unit systemd generates for ``~/.lody``.

    ``BindsTo=`` takes a literal unit name: this systemd does not expand
    ``%h`` in a dependency directive, and an unresolved name would leave the
    binding empty while still reading like a guard. The escape therefore runs
    against the owner's real home, and the drop-in consumes its output rather
    than repeating the path.
    """
    derive = find_yaml_task(load_yaml_tasks(LODY_DAEMON_TASKS), MOUNT_UNIT_TASK)
    argv = typ.cast("list[str]", task_module(derive, "ansible.builtin.command")["argv"])
    expected = [
        "systemd-escape",
        "--path",
        "--suffix=mount",
        "{{ ansible_env.HOME }}/.lody",
    ]
    assert argv == expected, (
        "the unit name must come from systemd's own escape of the owner's home"
    )
    assert derive["when"] == "agent_tools_lody_shared_storage_enabled | bool", (
        "a host without the mount has no unit to bind to"
    )
    assert derive["register"] == "agent_tools_lody_mount_unit_name", (
        "the drop-in reads this task's output"
    )
    guard = find_yaml_task(
        load_yaml_tasks(LODY_DAEMON_TASKS),
        "Install the Lody shared-storage mount guard",
    )
    content = typ.cast("str", task_module(guard, "ansible.builtin.copy")["content"])
    assert content.count("agent_tools_lody_mount_unit_name.stdout") == 2, (
        f"both dependency directives must read the derived name; got {content!r}"
    )


def test_mount_guard_skips_a_dry_run_without_its_directory() -> None:
    """Check mode cannot write the guard into a directory it did not create."""
    guard = find_yaml_task(
        load_yaml_tasks(LODY_DAEMON_TASKS),
        "Install the Lody shared-storage mount guard",
    )
    assert guard["when"] == [
        "agent_tools_lody_shared_storage_enabled | bool",
        (
            "not (ansible_check_mode and "
            "(agent_tools_lody_daemon_dropin_dir.changed | default(false)))"
        ),
    ], "the guard must follow shared storage and a real drop-in directory"


def test_a_dry_run_ends_cleanly_while_identities_are_pending() -> None:
    """Check mode must stop, not fail, when the identities do not exist yet."""
    pending = (
        "ansible_facts.getent_passwd[agent_tools_user] is none "
        "or ansible_facts.getent_group[lody_engine_group] is none"
    )
    end = _block_task("End the dry run while the storage identities are pending")
    assert end["ansible.builtin.meta"] == "end_host", (
        "the dry run must end for the host rather than fail"
    )
    clauses = [str(clause).strip() for clause in typ.cast("list[str]", end["when"])]
    assert clauses == ["ansible_check_mode", pending], (
        f"only a dry run with pending identities may end early; got {clauses!r}"
    )
