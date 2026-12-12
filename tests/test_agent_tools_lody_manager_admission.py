"""Contract tests for the owner user-manager restart's admission gate.

Restarting ``user@<uid>.service`` stops every user service, compile admission
included, so the storage entry point restarts it only on a migrating run whose
supervisor last reported no held token and no waiting request. These tests pin
that gate: when the restart and its refusal fire, that a host without compile
admission can opt out, that the probe reaches the owner's own supervisor, and
that the quiet verdict reads counts rather than either readiness flag.
"""

import typing as typ

import jinja2
import pytest
from lody_storage_task_utils import (
    block_names as _block_names,
)
from lody_storage_task_utils import (
    block_task as _block_task,
)
from test_yaml_task_utils import (
    task_fires,
    task_module,
)

RESTART_TASK = "Restart the owner's user manager when compile admission last read quiet"
REFUSAL_TASK = "Refuse to restart the owner's user manager outside a migration"
QUIET_TASK = "Record whether compile admission is quiet"
PROBE_TASK = "Probe the owner's compile admission before restarting its manager"


@pytest.mark.parametrize("action", ["migrate", "already-mounted", "mount-empty"])
@pytest.mark.parametrize("has_lody", [False, True])
@pytest.mark.parametrize("is_quiet", [False, True])
def test_the_user_manager_restarts_only_for_a_quiet_migration(
    action: str, has_lody: bool, is_quiet: bool
) -> None:
    """The owner's manager restarts only when a migrating run last read quiet.

    The restart stops every user service, including compile admission. Only a
    migrating run has stopped Lody first, and ADR 011 requires a quiet,
    accounted drain before admission is stopped, so a build holding a token
    refuses exactly as a non-migrating run does.
    """
    variables = {
        "agent_tools_lody_owner_manager_has_lody": has_lody,
        "agent_tools_lody_storage_action": action,
        "agent_tools_lody_owner_manager_refresh": True,
        "agent_tools_lody_admission_quiet": is_quiet,
        "ansible_check_mode": False,
    }

    def fires(name: str) -> bool:
        """Return whether every ``when`` clause of task *name* holds."""
        return task_fires(_block_task(name), variables)

    needs_refresh = not has_lody
    is_migrating = action == "migrate"
    assert fires(RESTART_TASK) is (needs_refresh and is_migrating and is_quiet), (
        variables
    )
    assert fires(REFUSAL_TASK) is (
        needs_refresh and (not is_migrating or not is_quiet)
    ), variables


@pytest.mark.parametrize("is_quiet", [False, True])
def test_a_host_without_compile_admission_takes_the_unverified_restart(
    is_quiet: bool,
) -> None:
    """The gate is opt-out only for a host that runs no admission.

    The packaged role installs no compile admission, so a scenario that cannot
    probe one sets the switch false rather than failing every converge; the
    switch must then neither probe nor refuse.
    """
    variables = {
        "agent_tools_lody_owner_manager_has_lody": False,
        "agent_tools_lody_storage_action": "migrate",
        "agent_tools_lody_owner_manager_refresh": False,
        "agent_tools_lody_admission_quiet": is_quiet,
        "ansible_check_mode": False,
    }

    def fires(name: str) -> bool:
        """Return whether every ``when`` clause of task *name* holds."""
        return task_fires(_block_task(name), variables)

    assert not fires(PROBE_TASK), "a host without admission must not probe it"
    assert not fires(QUIET_TASK), "a host without admission has nothing to read"
    assert fires(RESTART_TASK), "the unverified restart is the opted-out path"
    assert not fires(REFUSAL_TASK), "opting out must not refuse the run"


def test_the_admission_probe_runs_as_the_owner_and_cannot_stop_the_play() -> None:
    """The probe must reach the owner's socket, run for real, and never fail.

    The status socket is owner-only and its path comes from the caller's UID,
    so a probe as root would address root's manager. It runs in check mode
    because the plan reports whether a real run would restart, and a failure is
    recorded as a refusal rather than raised.
    """
    probe = _block_task(PROBE_TASK)
    argv = typ.cast("list[str]", task_module(probe, "ansible.builtin.command")["argv"])
    assert argv == [
        "{{ agent_tools_home }}/.local/bin/build-limits-status",
        "--json",
    ], "the probe must run the owner's status command and read the raw document"
    assert probe["become_user"] == "{{ agent_tools_user }}", (
        "the supervisor socket answers only the owner's own UID"
    )
    assert probe["environment"] == "{{ lody_owner_user_environment }}", (
        "the probe must address the owner's runtime directory and bus"
    )
    assert probe.get("check_mode") is False, "the plan needs a real probe"
    assert probe["failed_when"] is False, (
        "an unreachable supervisor must reach the refusal, not stop the play"
    )
    assert probe["changed_when"] is False, "a read-only probe reports no change"
    assert probe["register"] == "agent_tools_lody_admission_probe", (
        "the quiet predicate must read this probe's result"
    )
    names = _block_names()
    assert names.index(PROBE_TASK) < names.index(RESTART_TASK), (
        "admission must be probed before the manager is restarted"
    )


def test_the_refusal_explains_only_the_reason_that_applies() -> None:
    """A non-migrating refusal must not claim a migration finished.

    The refusal fires for a migrating run whose admission is busy *and* for any
    other run whose manager lacks the group. Telling the operator of a
    ``mount-empty`` host that "the migration itself has finished" sends them to
    a rerun that has nothing to do with the remedy, which is the same manual
    restart in both cases.
    """
    task = _block_task(REFUSAL_TASK)
    message = str(task_module(task, "ansible.builtin.fail")["msg"])
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=False)

    def render(action: str) -> str:
        """Render the refusal for one storage action, whitespace collapsed."""
        text = environment.from_string(message).render(
            agent_tools_lody_storage_action=action,
            agent_tools_lody_owner_manager_uid="1000",
            lody_engine_group="lody",
        )
        return " ".join(text.split())

    migrating, other = render("migrate"), render("mount-empty")
    assert "The migration itself has finished" in migrating, migrating
    assert "did not migrate" not in migrating, migrating
    assert "The migration itself has finished" not in other, other
    assert "This run did not migrate" in other, other
    for text in (migrating, other):
        assert "systemctl restart user@1000.service" in text, text


def test_the_quiet_predicate_reads_counts_rather_than_readiness() -> None:
    """Quiet means no token held and nothing waiting, not `healthy`.

    The live supervisor reports `healthy: true` while groups hold tokens, so a
    predicate built on it would restart the manager mid-build. This task only
    reports the counts: the decision itself is the installed guard's, run
    twice so the two checks cannot drift, so the exemption is checked here and
    the predicate's behaviour in :mod:`test_admission_guard`.
    """
    task = _block_task(QUIET_TASK)
    expression = task_module(task, "ansible.builtin.set_fact")[
        "agent_tools_lody_admission_quiet"
    ]
    rendered = jinja2.Environment(autoescape=False).from_string(str(expression))
    variables = {"agent_tools_lody_admission_probe": {"rc": 0}}
    assert (
        rendered.render(
            agent_tools_lody_admission_verdict={"rc": 0}, **variables
        ).strip()
        == "True"
    ), "a reachable probe the guard accepted is quiet"
    for name, inputs in (
        ("a failed probe", {"probe": {"rc": 1}, "verdict": {"rc": 0}}),
        ("a refused document", {"probe": {"rc": 0}, "verdict": {"rc": 3}}),
        ("an unrun verdict", {"probe": {"rc": 0}, "verdict": {}}),
    ):
        values = {
            "agent_tools_lody_admission_probe": inputs["probe"],
            "agent_tools_lody_admission_verdict": inputs["verdict"],
        }
        assert rendered.render(**values).strip() == "False", name
    predicate = str(expression)
    for readiness in ("healthy", "'ready'"):
        assert readiness not in predicate, (
            f"readiness field {readiness!r} must not decide quiet; "
            "it is true while the pool is saturated"
        )
