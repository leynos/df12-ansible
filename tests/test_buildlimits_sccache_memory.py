"""The managed sccache server's memory can be bounded, without restarting it.

The bound lives in a drop-in, which is applied to the running unit without a
restart; a change to the unit file would instead queue the graceful supervisor
restart.
Nothing is bounded unless a variable is set. A hard limit below the memory the
server cannot give back would have the kernel kill inside a running unit, so the
role refuses to write one.

The behaviour tests run the actual task files with a controlled `systemctl` and
control group tree.
"""

from __future__ import annotations

import typing as typ

import pytest
import yaml
from sccache_memory_host import GIB, SETTINGS, UNIT, Host
from test_buildlimits_unit_contract import ADMISSION, defaults
from test_yaml_task_utils import load_yaml_tasks

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("name", SETTINGS)
def test_the_server_is_unbounded_by_default(name: str) -> None:
    """Every setting is opt-in."""
    assert defaults()[name] is None, f"{name} must be unset by default"


def test_the_default_changes_nothing(tmp_path: Path) -> None:
    """With nothing set, no drop-in is written and the manager is not asked."""
    host = Host(tmp_path, anonymous=GIB)

    assert host.converge(), "the unbounded converge must succeed"

    assert not host.drop_in.exists(), "no drop-in by default"
    assert not host.calls(), "no query, reload or write"


def test_an_owners_limit_is_left_alone_when_nothing_is_set(tmp_path: Path) -> None:
    """The role manages nothing, so it must not write what it finds."""
    host = Host(tmp_path, anonymous=GIB, systemd=257)
    host.drop_in.parent.mkdir()
    host.drop_in.with_name("50-owner.conf").write_text("[Service]\nMemoryMax=8G\n")
    host.loads(MemoryMax=str(8 * GIB))

    assert host.converge(), "the unbounded converge must succeed"

    assert host.kernel() == ["max", "max", "max"], "the kernel is not written"
    assert not host.calls(), "no query, reload or write"


@pytest.mark.parametrize(("name", "directive"), SETTINGS.items())
def test_only_the_configured_directive_is_written(
    tmp_path: Path, name: str, directive: str
) -> None:
    """Each setting renders its own directive and no other."""
    host = Host(tmp_path, anonymous=GIB)
    value = "continue" if directive == "OOMPolicy" else "48G"

    assert host.converge(**{name: value}), "the bound must be applied"

    assert host.sections() == {"Service": {directive: value}}, "in [Service] only"
    assert "daemon-reload" in host.calls(), "a reload applies the bound"
    assert "restart" not in host.calls(), "nothing may restart"


def test_unsetting_removes_the_drop_in_and_reloads(tmp_path: Path) -> None:
    """The bound is withdrawn without touching the owner's own drop-ins."""
    host = Host(tmp_path, anonymous=GIB)
    assert host.converge(admission_sccache_memory_max="48G"), (
        "the bound must be applied"
    )
    owner = host.drop_in.with_name("50-owner.conf")
    owner.write_text("[Service]\n")
    host.trace.unlink()

    assert host.converge(), "withdrawing must succeed"

    assert not host.drop_in.exists(), "the role's drop-in goes"
    assert owner.exists(), "the owner's drop-ins stay"
    assert "daemon-reload" in host.calls(), "removal needs a manager reload"


def test_a_limit_below_unreclaimable_memory_is_refused(tmp_path: Path) -> None:
    """Applying it would kill inside the running server, so nothing is written."""
    host = Host(tmp_path, anonymous=8 * GIB)

    assert not host.converge(admission_sccache_memory_max="4G"), (
        "the limit must be refused"
    )

    assert not host.drop_in.exists(), "a refused limit writes nothing"
    assert "daemon-reload" not in host.calls(), "a refused limit is not applied"


def test_the_limit_the_server_must_fit_is_in_whole_pages(tmp_path: Path) -> None:
    """The kernel rounds 4097 bytes down to one 4096-byte page."""
    host = Host(tmp_path, anonymous=4096)

    assert not host.converge(admission_sccache_memory_max="4097"), (
        "the limit must be refused"
    )

    assert not host.drop_in.exists(), "a refused limit writes nothing"


def test_a_manager_that_does_not_answer_stops_the_run(tmp_path: Path) -> None:
    """A limit that could not be checked against the server is not written."""
    host = Host(tmp_path, anonymous=GIB, manager="silent")

    assert not host.converge(admission_sccache_memory_max="4G"), (
        "an unanswered query must stop the run"
    )

    assert not host.drop_in.exists(), "an unchecked limit writes nothing"


@pytest.mark.parametrize("name", SETTINGS)
def test_a_deferred_run_writes_no_bound(tmp_path: Path, name: str) -> None:
    """Any later reload would apply it, to a server that may have grown."""
    host = Host(tmp_path, anonymous=GIB)
    value = "continue" if name.endswith("policy") else "4G"

    assert host.converge(admission_activate=False, **{name: value}), (
        "a deferred run must succeed"
    )

    assert not host.drop_in.exists(), "nothing may wait for an unchecked reload"
    assert "daemon-reload" not in host.calls(), "a deferred run does not reload"


def test_a_bound_that_cannot_be_applied_is_withdrawn(tmp_path: Path) -> None:
    """A failed reload must not leave the limit for a later, unchecked one."""
    host = Host(tmp_path, anonymous=GIB, manager="stuck")

    assert not host.converge(admission_sccache_memory_max="4G"), (
        "a failed reload must fail the run"
    )

    assert "daemon-reload" in host.calls(), "the reload was attempted"
    assert host.directives() == {}, "the unapplied limit is withdrawn"


def test_shared_memory_counts_against_a_new_limit(tmp_path: Path) -> None:
    """Shared memory cannot be dropped like page cache."""
    host = Host(tmp_path, anonymous=GIB)
    host.hold(GIB, shared=5 * GIB)

    assert not host.converge(admission_sccache_memory_max="4G"), (
        "the limit must be refused"
    )
    assert not host.drop_in.exists(), "a refused limit writes nothing"


def test_a_deferred_run_leaves_the_removal_for_activation(tmp_path: Path) -> None:
    """A removal would take effect at an unchecked reload, so it waits."""
    host = Host(tmp_path, anonymous=GIB)
    assert host.converge(admission_sccache_memory_max="4G"), "the bound is applied"
    host.trace.unlink()

    assert host.converge(admission_activate=False), "a deferred run succeeds"

    assert host.directives() == {"MemoryMax": "4G"}, "the drop-in stays"
    assert "daemon-reload" not in host.calls(), "a deferred run does not reload"

    assert host.converge(), "activation succeeds"

    assert not host.drop_in.exists(), "activation removes it"
    assert "daemon-reload" in host.calls(), "the removal is loaded"


def test_a_drop_in_changed_without_a_reload_is_reloaded(tmp_path: Path) -> None:
    """An interrupted run leaves a file that the manager has not read."""
    host = Host(tmp_path, anonymous=GIB)
    assert host.converge(admission_sccache_memory_max="4G"), "the bound is applied"
    host.loads(MemoryMax="infinity")
    host.trace.unlink()

    assert host.converge(admission_sccache_memory_max="4G"), "the run repeats"

    assert "daemon-reload" in host.calls(), "the stale manager is reloaded"


@pytest.mark.parametrize("systemd", [257, 258])
def test_an_override_of_the_requested_bound_fails_the_run(
    tmp_path: Path, systemd: int
) -> None:
    """The owner's runtime limit wins, so the run must not report the bound."""
    host = Host(tmp_path, anonymous=GIB, systemd=systemd)
    host.control.mkdir(parents=True)
    override = host.control / "50-MemoryMax.conf"
    override.write_text("[Service]\nMemoryMax=infinity\n")

    result = host.harness.converge(host.variables(admission_sccache_memory_max="4G"))

    assert not result.is_successful(), "an overridden bound must fail"
    report = host.failures()
    for named in ("MemoryMax", "4294967296", "infinity", str(override)):
        assert named in report, f"{named} is missing from {report}"
    assert not host.drop_in.exists(), "the role's drop-in is withdrawn"
    assert override.exists(), "the owner's override stays"
    assert host.kernel()[1] == "max", "the kernel is left as the owner has it"


def test_an_unchanged_bound_is_not_reloaded_again(tmp_path: Path) -> None:
    """A second run with the manager up to date leaves it alone."""
    host = Host(tmp_path, anonymous=GIB)
    assert host.converge(admission_sccache_memory_max="4G"), "the bound must be applied"
    host.trace.unlink()

    assert host.converge(admission_sccache_memory_max="4G"), "the run repeats"

    assert "daemon-reload" not in host.calls(), "nothing to reload"


@pytest.mark.parametrize("anonymous", [None, GIB], ids=["stopped", "small"])
def test_a_limit_the_server_fits_is_written(
    tmp_path: Path, anonymous: int | None
) -> None:
    """A stopped server, or one well inside the limit, is bounded."""
    host = Host(tmp_path, anonymous=anonymous)

    assert host.converge(admission_sccache_memory_max="4G"), "the limit fits"

    assert host.directives() == {"MemoryMax": "4G"}, "the drop-in carries the limit"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("admission_sccache_memory_max", "4GB"),
        ("admission_sccache_memory_high", "lots"),
        ("admission_sccache_memory_swap_max", "-1"),
        ("admission_sccache_oom_policy", "kill"),
        ("admission_sccache_memory_high", "0"),
        ("admission_sccache_memory_max", "0"),
        ("admission_sccache_memory_max", "000G"),
        ("admission_sccache_memory_high", "8388608T"),
        ("admission_sccache_memory_swap_max", "999999999999999T"),
    ],
)
def test_an_unsupported_value_is_refused(tmp_path: Path, name: str, value: str) -> None:
    """Systemd ignores a malformed, zero or oversized limit, leaving no bound.

    The server is stopped, so no other check can refuse the value.
    """
    host = Host(tmp_path, anonymous=None)

    assert not host.converge(**{name: value}), "the value must be refused"

    assert not host.drop_in.exists(), "a refused value writes nothing"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("admission_sccache_memory_swap_max", "0"),
        ("admission_sccache_memory_max", "infinity"),
        ("admission_sccache_memory_high", "8388607T"),
    ],
)
def test_a_value_at_the_edge_is_written(tmp_path: Path, name: str, value: str) -> None:
    """The refusals above must not cover values that systemd applies."""
    host = Host(tmp_path, anonymous=None)

    assert host.converge(**{name: value}), "the value must be accepted"

    assert host.directives() == {SETTINGS[name]: value}, "written as given"


def test_the_unit_file_carries_no_bound() -> None:
    """A unit edit restarts the supervisor, so the bound stays in the drop-in."""
    text = (ADMISSION / f"templates/{UNIT}.j2").read_text(encoding="utf-8")
    for directive in SETTINGS.values():
        assert f"\n{directive}=" not in text, "bound before the first start"


def _position(included: str) -> tuple[int, dict[str, object]]:
    """Return where the role's main file names *included*, and that task."""
    tasks = load_yaml_tasks(ADMISSION / "tasks/main.yml")
    for position, task in enumerate(tasks):
        for action in ("ansible.builtin.include_tasks", "ansible.builtin.import_tasks"):
            if task.get(action) == included:
                return position, task
    msg = f"main.yml does not name {included}"
    raise AssertionError(msg)


def test_the_role_bounds_the_server_before_activation() -> None:
    """A first start must already carry the bound, on every run."""
    bound, task = _position("sccache_memory.yml")

    assert "when" not in task, "no condition may skip the bound"
    assert bound < _position("activate.yml")[0], "bounded before the start"


@pytest.mark.parametrize(
    ("high", "limit", "accepted"),
    [
        ("3G", "2G", False),
        ("2147483649", "2G", False),
        ("2G", "2G", True),
        ("infinity", "2G", True),
        ("3G", "infinity", True),
    ],
)
def test_a_throttle_above_the_ceiling_is_refused(
    tmp_path: Path, high: str, limit: str, accepted: bool
) -> None:
    """The kernel would reach the ceiling first and never throttle."""
    host = Host(tmp_path, anonymous=None)

    result = host.converge(
        admission_sccache_memory_high=high, admission_sccache_memory_max=limit
    )

    assert result is accepted, (high, limit)
    assert host.drop_in.exists() is accepted, "a refused pair writes nothing"


@pytest.mark.parametrize("name", SETTINGS)
def test_the_settings_are_in_the_argument_specs(name: str) -> None:
    """Operators can discover the settings; none declares a default."""
    specs = yaml.safe_load(
        (ADMISSION / "meta/argument_specs.yml").read_text(encoding="utf-8")
    )
    option = specs["argument_specs"]["main"]["options"][name]
    assert "default" not in option, "the unit file stays unchanged"


def test_a_bad_value_is_refused_before_the_role_changes_the_host() -> None:
    """The value checks run ahead of the install and of the units."""
    checked, task = _position("sccache_memory_values.yml")

    assert "when" not in task, "no condition may skip the checks"
    assert checked < _position("install.yml")[0], "checked before any install"


@pytest.mark.parametrize("manager", ["current", "stuck"])
def test_a_drop_in_the_role_did_not_write_is_kept(tmp_path: Path, manager: str) -> None:
    """Unset variables, even on a failing run, leave a handwritten file alone."""
    host = Host(tmp_path, anonymous=GIB, manager=manager)
    host.drop_in.parent.mkdir()
    host.drop_in.write_text("[Service]\nMemoryMax=8G\n")

    host.converge()

    assert host.drop_in.read_text() == "[Service]\nMemoryMax=8G\n", "kept"


def test_every_directive_is_written_in_the_service_section(tmp_path: Path) -> None:
    """Outside `[Service]` systemd ignores them."""
    host = Host(tmp_path, anonymous=GIB)
    wanted = {"MemoryHigh": "3G", "MemoryMax": "4G", "MemorySwapMax": "0"}
    wanted["OOMPolicy"] = "continue"

    assert host.converge(**{
        name: wanted[directive] for name, directive in SETTINGS.items()
    }), "the bound must be applied"

    assert host.sections() == {"Service": wanted}, "one section holds them all"


@pytest.mark.parametrize("activate", [True, False])
def test_a_waiting_limit_the_server_outgrew_stops_the_run(
    tmp_path: Path, activate: bool
) -> None:
    """Whatever this run asks for, a reload would first load the waiting file."""
    host = Host(tmp_path, anonymous=GIB)
    assert not host.converge(
        admission_sccache_memory_max="4G",
        memory_test_kill_after="Install the sccache server memory drop-in",
    ), "the run is killed before it reloads"
    host.hold(8 * GIB)
    host.trace.unlink(missing_ok=True)

    result = host.converge(
        admission_activate=activate, admission_sccache_memory_max="16G"
    )

    assert not result, "the waiting limit must stop the run"
    assert "20-memory.conf waits for a manager reload" in host.failures(), "named"
    assert "daemon-reload" not in host.calls(), "nothing loads it"


def test_the_check_precedes_the_roles_first_reload() -> None:
    """The archive timer's retirement reloads the manager before the bound."""
    checked, task = _position("sccache_memory_preflight.yml")

    assert "when" not in task, "no condition may skip the check"
    assert checked < _position("archive_units.yml")[0], "checked first"
    assert checked < _position("archive_timer.yml")[0], "checked before a reload"
    assert checked < _position("archive_unit_reload.yml")[0], "and before this one"
    assert checked < _position("activate.yml")[0], "checked before activation"
