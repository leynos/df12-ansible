"""Contract tests for how the storage role installs and runs the guard.

The predicate's behaviour is specified in :mod:`test_admission_guard`; this
module pins the wiring that makes it reachable at the moment it matters. The
guard is installed by the root storage play, which ``site.yml`` runs *before*
the owner's play installs the CodeGraph launcher, so the guard cannot live in
the launcher package and cannot be read from a home directory. It is a file
under ``/usr/local/libexec`` and the restart runs it as ``python3 -I <path>``.

Why a file rather than a heredoc matters: a heredoc inside a YAML block scalar
is delivered with the scalar's indentation, which ``python3 -c`` rejects with
an ``IndentationError``. The guard would then exit non-zero on every probe and
refuse every migration instead of protecting it.

The restart itself is the named command in
``files/lody_manager_refresh.py``. This module pins the role's wiring to it:
the two installation tasks, the argument vector, and the refusal that reports
its status. The command's own decisions are specified in
:mod:`test_lody_manager_refresh`, so nothing here pins script text.

Run with::

    uv run pytest tests/test_admission_guard_role.py
"""

from __future__ import annotations

import typing as typ

import jinja2
from admission_guard_fixtures import GUARD_PATH
from conftest import REPO_ROOT
from lody_storage_task_utils import block_names as _block_names
from lody_storage_task_utils import block_task as _block_task
from test_yaml_task_utils import task_module

ROLE_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/defaults/main.yml"
)
RESTART_TASK = "Restart the owner's user manager when compile admission last read quiet"
REFUSAL_TASK = "Refuse to restart the owner's user manager outside a migration"
INSTALL_TASK = "Install the compile-admission guard"
COMMAND_TASK = "Install the guarded user-manager restart command"
VERDICT_TASK = "Judge the compile-admission probe with the installed guard"
QUIET_TASK = "Record whether compile admission is quiet"
PROBE_TASK = "Probe the owner's compile admission before restarting its manager"

# The gate flag is a Jinja conditional rather than a literal, so the test
# renders it the way the role will, through Ansible's `bool` filter.
_ENVIRONMENT = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=False)
_ENVIRONMENT.filters["bool"] = bool


def _storage_task(name: str) -> tuple[dict[str, object], dict[str, object]]:
    """Return the named storage task and its ``ansible.builtin.command`` args."""
    task = _block_task(name)
    return task, task_module(task, "ansible.builtin.command")


def _restart_argv() -> list[str]:
    """Return the restart's argument vector as the role writes it."""
    _, command = _storage_task(RESTART_TASK)
    argv = command["argv"]
    assert isinstance(argv, list), "the restart must pass an explicit argv list"
    return [str(item) for item in typ.cast("list[object]", argv)]


def _gate_flag(*, is_refresh_enabled: bool) -> str:
    """Render the restart's gate argument for one role setting.

    Parameters
    ----------
    is_refresh_enabled : bool
        The value of ``agent_tools_lody_owner_manager_refresh`` the role sees.

    Returns
    -------
    str
        ``--gated`` when the probe must decide the restart, ``--ungated`` when
        the host runs no compile admission.
    """
    argv = _restart_argv()
    return _ENVIRONMENT.from_string(argv[3]).render(
        agent_tools_lody_owner_manager_refresh=is_refresh_enabled
    )


def test_the_role_installs_the_guard_where_the_restart_reads_it() -> None:
    """The install task, the role default and the argv must agree.

    The restart reads the guard from a fixed root-owned path, so the three
    places that name it cannot drift apart without the guard going missing at
    exactly the moment it protects the restart.
    """
    install = task_module(_block_task(INSTALL_TASK), "ansible.builtin.copy")
    assert install["src"] == GUARD_PATH.name, "the source must be the checked-in guard"
    assert install["dest"] == "{{ agent_tools_lody_admission_guard_path }}", (
        "the install must land where the restart reads it"
    )
    assert (install["owner"], install["group"], install["mode"]) == (
        "root",
        "root",
        "0644",
    ), "the guard is root-owned and only has to be readable"
    default = ROLE_DEFAULTS.read_text(encoding="utf-8")
    assert "agent_tools_lody_admission_guard_path: /usr/local/libexec/" in default, (
        "the guard must be installed outside every home directory"
    )


def test_the_role_installs_the_restart_command_where_argv_reads_it() -> None:
    """The command's own install task, default and argv must agree too.

    The restart runs ``python3 -I <path>`` from a fixed path rather than a
    repository checkout, because the root play has no checkout and because a
    relative invocation would run whatever the play's directory holds. The
    install, the role default and the argv are the three places that name that
    path, and a mismatch between any two is a missing file at the moment the
    restart is dispatched.
    """
    install = task_module(_block_task(COMMAND_TASK), "ansible.builtin.copy")
    assert install["src"] == "lody_manager_refresh.py", (
        "the installed file must be the checked-in command"
    )
    assert install["dest"] == "{{ agent_tools_lody_manager_refresh_path }}", (
        "the install must land where the restart's argv reads it"
    )
    assert (install["owner"], install["group"], install["mode"]) == (
        "root",
        "root",
        "0644",
    ), "the command holds no secret and is only ever read by python3"
    default = ROLE_DEFAULTS.read_text(encoding="utf-8")
    assert "agent_tools_lody_manager_refresh_path: /usr/local/libexec/" in default, (
        "the command must be installed outside every home directory"
    )
    assert _restart_argv()[2] == "{{ agent_tools_lody_manager_refresh_path }}", (
        "the restart must run the file this task installs"
    )


def test_the_helpers_are_installed_before_the_task_that_reads_them() -> None:
    """The root play must install both helpers before the restart runs them.

    ``site.yml`` runs this storage play before the owner's play installs the
    launcher, so the installs have to happen here. A helper that appears later
    in the workflow than the restart would be absent on a first converge.

    The order spans phase files now, so it is read from the flattened workflow
    rather than from one file's block: an install that drifted outside the
    ``Manage shared Lody storage`` block would run on hosts the restart never
    reaches, and a restart that drifted outside it would run unguarded.
    """
    names = _block_names()
    assert (
        names.index(INSTALL_TASK)
        < names.index(VERDICT_TASK)
        < names.index(RESTART_TASK)
    ), "the guard must be on disk before either check reads it"
    assert names.index(COMMAND_TASK) < names.index(RESTART_TASK), (
        "the command must be on disk before the restart runs it"
    )


def test_the_restart_runs_the_installed_command_in_its_own_process() -> None:
    """The decision and the stop must share one process, through the command.

    ADR 011 requires the deciding check "immediately before" the stop. Two
    Ansible tasks are seconds apart, and a compiler group admitted in between is
    killed by the restart, so the installed command runs the probe, asks the
    guard, and issues ``systemctl`` itself. This test pins only that the role
    hands that command its inputs: the command's own decisions are specified in
    :mod:`test_lody_manager_refresh`.
    """
    argv = _restart_argv()
    assert argv[:3] == [
        "python3",
        "-I",
        "{{ agent_tools_lody_manager_refresh_path }}",
    ], "the installed command must run as a script, isolated from site packages"
    assert argv[4:6] == [
        "{{ agent_tools_home }}/.local/bin/build-limits-status",
        "{{ agent_tools_lody_admission_guard_path }}",
    ], "the probe and the guard are the command's inputs, not a script here"
    assert argv[6:] == [
        "{{ agent_tools_user }}",
        "{{ lody_owner_runtime_dir }}",
        "{{ agent_tools_lody_owner_manager_uid }}",
    ], "the owner identity is data the command acts on"
    assert "bash" not in argv, "no shell may stand between the decision and the stop"
    assert "systemctl" not in argv, "the stop belongs to the command, not this argv"


def test_the_first_check_runs_the_installed_guard_too() -> None:
    """Both checks must be the one predicate, run from the installed file.

    A separate Jinja predicate had already drifted: `| int` reads `null` and
    `"0"` as zero where the guard refuses them, so the plan could report a
    document as quiet that the restart would reject. The first check therefore
    pipes the probe's standard output to the same installed guard, from the
    same path, before the restart is dispatched.
    """
    verdict, command = _storage_task(VERDICT_TASK)
    assert command["argv"] == [
        "python3",
        "-I",
        "{{ agent_tools_lody_admission_guard_path }}",
    ], "the first check must run the installed guard as the restart does"
    assert command["stdin"] == (
        "{{ agent_tools_lody_admission_probe.stdout | default('') }}"
    ), "the guard decides the probe's own document, unparsed"
    assert verdict["register"] == "agent_tools_lody_admission_verdict", (
        "the quiet verdict must read this check's status"
    )
    assert verdict["failed_when"] is False, "a refusal is a verdict, not a failed task"
    names = _block_names()
    assert names.index(INSTALL_TASK) < names.index(VERDICT_TASK), (
        "the guard must be on disk before either check reads it"
    )
    assert names.index(PROBE_TASK) < names.index(VERDICT_TASK), (
        "the verdict must decide the probe's document"
    )
    assert names.index(VERDICT_TASK) < names.index(RESTART_TASK), (
        "the plan must be decided before the restart is dispatched"
    )


def test_the_refusal_reads_the_status_the_restart_registers() -> None:
    """The later guard's refusal must reach the task that reports it.

    The command accepts exit 3 as its own guard's refusal, so something has to
    turn that status into the operator's diagnostic. The refusal's ``when``
    clause therefore has to read the restart task's registered result. A name
    one character off is never defined, the branch is silently false, and a
    refusing run reports success while the owner's manager still lacks the
    group -- the precise failure the second check exists to prevent.
    """
    register = str(_block_task(RESTART_TASK)["register"])
    clauses = _block_task(REFUSAL_TASK)["when"]
    assert isinstance(clauses, list), "the refusal must carry a list of when clauses"
    matched = [str(clause) for clause in clauses if f"{register}.rc" in str(clause)]
    assert matched, (
        f"the refusal must read {register}.rc, the status the restart registers; "
        f"its clauses were {clauses!r}"
    )


def test_the_restart_skips_the_guard_on_an_opted_out_host() -> None:
    """A host that runs no compile admission must not probe or refuse.

    ``build-limits-status`` is absent there, so probing would refuse the
    unverified restart the operator opted into. The gate is a required
    ``--gated``/``--ungated`` argument, so the role switches the probe and the
    guard off together, in one place, and the command cannot fall into a third
    branch that neither arm was chosen for.
    """
    assert _gate_flag(is_refresh_enabled=True) == "--gated", (
        "a managed host must probe and guard before it restarts"
    )
    assert _gate_flag(is_refresh_enabled=False) == "--ungated", (
        "an opted-out host must skip the probe entirely"
    )
    template = _restart_argv()[3]
    assert "--gated" in template and "--ungated" in template, (
        "the role must choose between both flags explicitly, so a host that "
        "opted out never renders an empty argument the command has to guess at"
    )
