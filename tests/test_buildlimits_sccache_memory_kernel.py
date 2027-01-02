"""The running server's kernel limits follow the sccache memory bound.

systemd 257 reports the drop-in's values after a `daemon-reload` but leaves a
running unit's control group unchanged, so these tests require the control
group files themselves to change, with expected values written out here.
"""

from __future__ import annotations

import typing as typ

import pytest
import yaml
from ansible.module_utils.common.arg_spec import ArgumentSpecValidator
from sccache_memory_host import GIB, Host
from test_buildlimits_unit_contract import ADMISSION

if typ.TYPE_CHECKING:
    from pathlib import Path

BOUND = {
    "admission_sccache_memory_high": "3G",
    "admission_sccache_memory_max": "4G",
    "admission_sccache_memory_swap_max": "0",
}
BOUND_IN_KERNEL = ["3221225472", "4294967296", "0"]
UNBOUNDED = ["max", "max", "max"]


@pytest.mark.parametrize("systemd", [257, 258])
def test_the_running_server_holds_the_bound_and_loses_it_again(
    tmp_path: Path, systemd: int
) -> None:
    """A reload alone is not enough on systemd 257."""
    host = Host(tmp_path, anonymous=GIB, systemd=systemd)

    assert host.converge(**BOUND), "the bound must be applied"

    assert host.kernel() == BOUND_IN_KERNEL, "the kernel must hold the bound"
    assert host.runtime_files() == [], "no runtime drop-in may stay behind"
    assert "restart" not in host.calls(), "nothing may restart"

    assert host.converge(), "withdrawing must succeed"

    assert host.kernel() == UNBOUNDED, "the kernel must let the bound go"
    assert host.runtime_files() == [], "no runtime drop-in may stay behind"


def test_a_second_run_changes_nothing(tmp_path: Path) -> None:
    """Once the kernel holds the bound, it is not written again."""
    host = Host(tmp_path, anonymous=GIB, systemd=257)
    host.harness.idempotence(host.variables(**BOUND))

    assert host.calls().count("set-property") == 1, "written once"


def test_every_call_reaches_the_same_user_manager(tmp_path: Path) -> None:
    """The guard, the reload and the kernel writes share one runtime directory."""
    host = Host(tmp_path, anonymous=GIB, systemd=257)

    assert host.converge(**BOUND), "the bound must be applied"

    used = {line.split()[0] for line in host.calls().splitlines()}
    assert used == {str(host.runtime_dir)}, "one manager"


def test_a_bound_left_by_a_reload_is_written_to_the_kernel(tmp_path: Path) -> None:
    """A host where an earlier run only reloaded is corrected."""
    host = Host(tmp_path, anonymous=GIB, systemd=257)
    assert host.converge(**BOUND), "the bound must be applied"
    for name in ("memory.high", "memory.max", "memory.swap.max"):
        (host.group / name).write_text("max\n")

    assert host.converge(**BOUND), "the run repeats"

    assert host.kernel() == BOUND_IN_KERNEL, "the kernel is corrected"


def test_a_deferred_removal_reaches_the_kernel_on_activation(tmp_path: Path) -> None:
    """A deferred run touches neither the drop-in nor the running server."""
    host = Host(tmp_path, anonymous=GIB, systemd=257)
    assert host.converge(**BOUND), "the bound must be applied"

    assert host.converge(admission_activate=False), "a deferred run succeeds"
    assert host.drop_in.exists(), "the drop-in stays"
    assert host.kernel() == BOUND_IN_KERNEL, "a deferred run writes no limit"

    assert host.converge(), "activation succeeds"
    assert host.kernel() == UNBOUNDED, "the kernel follows the removal"


@pytest.mark.parametrize(
    ("systemd", "verb"),
    [(257, "daemon-reload"), (258, "daemon-reload"), (257, "set-property")],
)
def test_a_withdrawn_bound_leaves_the_kernel_too(
    tmp_path: Path, systemd: int, verb: str
) -> None:
    """A step that took effect and then failed keeps nothing behind."""
    host = Host(tmp_path, anonymous=GIB, systemd=systemd, manager=verb)

    assert not host.converge(**BOUND), "the reported failure must fail the run"

    assert host.directives() == {}, "the role's settings are withdrawn"
    assert host.kernel() == UNBOUNDED, "no part of the bound is kept"
    assert host.runtime_files() == [], "no runtime drop-in may stay behind"


def test_a_runtime_limit_of_somebody_elses_is_not_replaced(tmp_path: Path) -> None:
    """Writing over it would lose it, so the run fails and names it."""
    host = Host(tmp_path, anonymous=GIB, systemd=257)
    host.control.mkdir(parents=True)
    foreign = host.control / "50-MemoryHigh.conf"
    foreign.write_text("[Service]\nMemoryHigh=1G\n")

    assert not host.converge(**BOUND), "the foreign limit must fail the run"

    assert host.directives() == {}, "the role's settings are withdrawn"
    assert foreign.read_text() == "[Service]\nMemoryHigh=1G\n", "left alone"
    assert "set-property" not in host.calls(), "nothing is written over it"


def test_check_mode_writes_nothing(tmp_path: Path) -> None:
    """A check run reports the difference and leaves it."""
    host = Host(tmp_path, anonymous=GIB, systemd=257)
    assert host.converge(**BOUND), "the bound must be applied"
    (host.group / "memory.max").write_text("max\n")
    host.trace.unlink()

    result = host.harness.check(host.variables(**BOUND))

    assert result.is_successful(), result
    assert host.kernel()[1] == "max", "nothing is written"
    assert "set-property" not in host.calls(), "nothing is written"


@pytest.mark.parametrize(
    "task",
    [
        "Install the sccache server memory drop-in",
        "Reload the owner's user manager for the memory bound",
        "Make the kernel hold the sccache server's memory limits",
        "Delete the emptied sccache server memory drop-in",
    ],
)
def test_a_withdrawal_that_is_killed_is_finished_by_the_next_run(
    tmp_path: Path, task: str
) -> None:
    """The emptied drop-in records the work until the kernel has let go."""
    host = Host(tmp_path, anonymous=GIB, systemd=257)
    assert host.converge(**BOUND), "the bound must be applied"

    assert not host.converge(memory_test_kill_after=task), "the run is killed"
    assert host.converge(), "the next run succeeds"

    assert host.kernel() == UNBOUNDED, "the kernel lets the bound go"
    assert host.manager_limits() == UNBOUNDED, "so does the manager"
    assert not host.drop_in.exists(), "the drop-in is gone"


@pytest.mark.parametrize("manager", ["current", "silent"])
def test_a_deferred_run_with_a_role_drop_in_only_reads_the_manager(
    tmp_path: Path, manager: str
) -> None:
    """The archive timer can reload a deferred run's manager, so it is read."""
    host = Host(tmp_path, anonymous=GIB)
    assert host.converge(**BOUND), "the bound must be applied"
    host.behave(manager)
    host.trace.unlink()

    assert host.converge(admission_activate=False), "a deferred run succeeds"

    calls = host.calls().splitlines()
    assert calls, "it asks the manager"
    assert all(" show " in call for call in calls), "it only reads"
    absent = "the limits could not be compared" in host.warnings()
    assert absent is (manager == "silent"), "an absent manager only warns"


@pytest.mark.parametrize("settings", [{}, BOUND])
def test_a_deferred_run_without_a_role_drop_in_leaves_the_manager_alone(
    tmp_path: Path, settings: dict[str, str]
) -> None:
    """There is no waiting limit of the role's to check."""
    host = Host(tmp_path, anonymous=GIB, manager="silent")

    assert host.converge(admission_activate=False, **settings), "it succeeds"

    assert not host.calls(), "the manager is not asked anything"


@pytest.mark.parametrize("emptied", [True, False])
def test_the_report_claims_an_emptied_drop_in_only_when_it_was(
    tmp_path: Path, *, emptied: bool
) -> None:
    """A drop-in that could not be emptied may still hold the bound."""
    host = Host(tmp_path, anonymous=GIB, manager="stuck")
    if not emptied:
        # Only the withdrawal loses its template, so emptying fails there.
        (rollback,) = tmp_path.rglob("sccache_memory_rollback.yml")
        text = rollback.read_text(encoding="utf-8")
        rollback.write_text(
            text.replace("buildlimits-sccache-memory.conf.j2", "absent.j2"),
            encoding="utf-8",
        )

    assert not host.converge(**BOUND), "a failed reload must fail the run"

    report = host.failures()
    assert ("leaves none of them in its drop-in" in report) is emptied, report
    assert (f"{host.drop_in} may still contain the bound" in report) is not emptied, (
        report
    )
    assert bool(host.directives()) is not emptied, "as the report says"


@pytest.mark.parametrize("policy", [None, "continue", "stop"])
def test_the_argument_specs_take_an_unset_or_supported_oom_policy(
    policy: str | None,
) -> None:
    """Role validation passes the unset value on, which means not managed."""
    specs = yaml.safe_load(
        (ADMISSION / "meta/argument_specs.yml").read_text(encoding="utf-8")
    )
    name = "admission_sccache_oom_policy"
    option = specs["argument_specs"]["main"]["options"][name]

    result = ArgumentSpecValidator({name: option}).validate({name: policy})

    assert not result.error_messages, result.error_messages
