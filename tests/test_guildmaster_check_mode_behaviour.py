"""Exercise activation against a readable journal with no startup capacity.

Only the production activation and verification task files run. Container and
kernel setup are irrelevant to this boundary, so fixture commands replace
systemctl and journalctl without touching the developer's services or journal.
"""

import dataclasses
import shutil
from pathlib import Path

import pytest
import yaml
from guildmaster_command_doubles import Answers, commands, install, spawn_daemon
from guildmaster_runner_events import RunnerEvent, failure_report, recording_runner
from guildmaster_verify_role_fixtures import show
from role_harness import RoleHarness, RoleHarnessConfig

# The verifier reads real processes; each test owns and reaps its own.
pytestmark = pytest.mark.usefixtures("guildmaster_stand_ins")

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_TASKS = (
    REPO_ROOT / "ansible/ansible_collections/df12/buildlimits/roles/guildmaster/tasks"
)

FIXTURE_PATH = "{{ guildmaster_fixture_bin }}:/usr/bin:/bin"


def _install_restart_handler(role: Path) -> None:
    """Copy the production handler with the fixture's command path applied.

    A handler runs outside the environment of the task that notified it, so
    the fixture scopes its own `PATH` to the handler's include. The handler's
    name and included file stay those of the production role.

    Parameters
    ----------
    role : Path
        The isolated role directory that receives the handler.
    """
    handlers = role / "handlers"
    handlers.mkdir()
    tasks = yaml.safe_load(
        (ROLE_TASKS.parent / "handlers/main.yml").read_text(encoding="utf-8")
    )
    for handler in tasks:
        included = handler.get("ansible.builtin.include_tasks")
        if isinstance(included, str):
            handler["ansible.builtin.include_tasks"] = {
                "file": included,
                "apply": {"environment": {"PATH": FIXTURE_PATH}},
            }
    (handlers / "main.yml").write_text(yaml.safe_dump(tasks), encoding="utf-8")


def _copy_role(tmp_path: Path, *, with_restart_handler: bool) -> tuple[Path, Path]:
    """Build the isolated role that owns the production task boundary.

    Parameters
    ----------
    tmp_path : Path
        Isolated collection root and runner state.
    with_restart_handler : bool
        Also install the production defaults, handler and `restart.yml`.

    Returns
    -------
    tuple[Path, Path]
        The collection root and the isolated role's `tasks` directory.
    """
    collections = tmp_path / "ansible_collections"
    tasks = collections / "dev_env_rocky_tests/role_harness/roles/guildmaster/tasks"
    tasks.mkdir(parents=True)
    copied = ("activate.yml", "verify.yml")
    if with_restart_handler:
        copied = (*copied, "restart.yml")
    for filename in copied:
        shutil.copy2(ROLE_TASKS / filename, tasks / filename)
    plugins = collections / "df12/buildlimits/plugins"
    modules = plugins / "modules"
    modules.mkdir(parents=True)
    shutil.copy2(
        ROLE_TASKS.parents[2] / "plugins/modules/guildmaster_info.py",
        modules / "guildmaster_info.py",
    )
    # The module shares the collection's query error, parser, pool reader and
    # runner, so the temporary collection exposes the shipped module_utils.
    (plugins / "module_utils").symlink_to(
        ROLE_TASKS.parents[2] / "plugins/module_utils"
    )
    if with_restart_handler:
        defaults = tasks.parent / "defaults"
        defaults.mkdir()
        shutil.copy2(ROLE_TASKS.parent / "defaults/main.yml", defaults / "main.yml")
        _install_restart_handler(tasks.parent)
    return collections, tasks


def _entry_tasks(*, with_restart_handler: bool) -> list[dict[str, object]]:
    """Render the role's entry tasks around production activation.

    Returns
    -------
    list[dict[str, object]]
        The optional notifying task followed by the activation import.
    """
    entry: list[dict[str, object]] = []
    if with_restart_handler:
        entry.append({
            "name": "Plan a capacity change that needs a restart",
            "ansible.builtin.file": {
                "path": "{{ guildmaster_planned_change }}",
                "state": "touch",
                "mode": "0600",
            },
            "notify": "Restart guildmaster after draining",
        })
    entry.append({
        "name": "Exercise production guildmaster activation",
        "ansible.builtin.import_tasks": "activate.yml",
        "environment": {"PATH": FIXTURE_PATH},
    })
    return entry


def _fixture_answers(
    capacity: int | None, service_is_active: bool, main_pid: int
) -> Answers:
    """Build the answers a read-only activation probe would give.

    Returns
    -------
    Answers
        An active, enabled pool that logged *capacity* and runs as *main_pid*,
        or a stopped one.
    """
    active_state = "active" if service_is_active else "inactive"
    unit_file_state = "enabled" if service_is_active else "disabled"
    # The service module needs both properties before it will plan a start or
    # accept that the unit is already enabled.
    properties = f"LoadState=loaded\nUnitFileState={unit_file_state}\n" + show(
        invocation="fixture-invocation" if service_is_active else "",
        active_state=active_state,
        main_pid=str(main_pid) if service_is_active else "0",
    )
    return Answers(
        shows=(properties,),
        journals={
            "fixture-invocation": (
                "" if capacity is None else f"token pool capacity {capacity}\n",
            )
        },
        unit_file_state=unit_file_state,
    )


@dataclasses.dataclass(frozen=True, slots=True)
class FixturePool:
    """The pool a fixture reports.

    Parameters
    ----------
    capacity : int or None
        The current invocation's logged capacity, or a readable empty journal.
    is_active : bool
        Whether the fixture reports an active, enabled pool.
    argv : tuple[str, ...]
        The arguments of the process the fixture reports as the main process.
    """

    capacity: int | None
    is_active: bool = True
    argv: tuple[str, ...] = ("--tokens=4",)


def _activation_harness(
    tmp_path: Path,
    pool: FixturePool,
    *,
    with_restart_handler: bool = False,
) -> tuple[RoleHarness, Path, list[RunnerEvent]]:
    """Copy the production task boundary and supply read-only service probes.

    Parameters
    ----------
    tmp_path : Path
        Isolated collection, command fixtures and runner state.
    pool : FixturePool
        The service state, journal and command line the fixture reports.
    with_restart_handler : bool
        Also copy the production handler and `restart.yml`, and notify the
        handler before activation flushes it.

    Returns
    -------
    tuple[RoleHarness, Path, list[RunnerEvent]]
        The harness, the fixture's command log and the run's events.
    """
    collections, tasks = _copy_role(tmp_path, with_restart_handler=with_restart_handler)
    (tasks / "main.yml").write_text(
        yaml.safe_dump(_entry_tasks(with_restart_handler=with_restart_handler)),
        encoding="utf-8",
    )
    command_log = tmp_path / "commands.jsonl"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    answers = _fixture_answers(pool.capacity, pool.is_active, spawn_daemon(pool.argv))
    install(bin_dir, answers, command_log)
    events: list[RunnerEvent] = []
    harness = RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.guildmaster",
        config=RoleHarnessConfig(
            collections_path=collections,
            repo_root=tmp_path,
            runner_run=recording_runner(events),
        ),
    )
    return harness, command_log, events


def _role_variables(tmp_path: Path) -> dict[str, object]:
    """Keep verification bounded and require the fixture's four-token pool."""
    return {
        "guildmaster_fixture_bin": str(tmp_path / "bin"),
        "guildmaster_start_timeout": 0,
        "guildmaster_tokens": 4,
        "guildmaster_planned_change": str(tmp_path / "planned-change"),
    }


def _assert_dry_run_queried_only_service_state(
    calls: list[list[str]], *, expectation: str
) -> None:
    """Require a dry run to inspect the service without reading the journal.

    Parameters
    ----------
    calls : list[list[str]]
        The fixture's recorded commands.
    expectation : str
        What the dry run was expected to do, used in failure messages.
    """
    assert calls, "check mode must inspect the existing service state"
    assert not any(call[0] == "journalctl" for call in calls), (
        f"{expectation}: a dry run must not require a startup message"
    )
    assert all(call[1] in {"show", "is-enabled"} for call in calls), (
        f"{expectation}: check mode must only query the service: {calls!r}"
    )


@pytest.mark.parametrize(
    ("is_active", "expectation", "is_change_planned"),
    [
        (True, "deferring capacity", False),
        (False, "planning a start", True),
    ],
    ids=["active-pool-without-startup-line", "stopped-disabled-pool"],
)
def test_check_mode_queries_service_state_without_mutating_it(
    tmp_path: Path, is_active: bool, expectation: str, is_change_planned: bool
) -> None:
    """A dry run neither verifies runtime capacity nor touches the service.

    An expired startup journal cannot force a dry run to restart an active
    pool, and a stopped pool's activation is planned, not performed.

    Parameters
    ----------
    tmp_path : Path
        Isolated collection, command fixtures and runner state.
    is_active : bool
        Whether the fixture reports an active, enabled pool.
    expectation : str
        What the dry run is expected to do, used in failure messages.
    is_change_planned : bool
        Whether the dry run must report a planned start and enable.
    """
    harness, command_log, events = _activation_harness(
        tmp_path, FixturePool(capacity=None, is_active=is_active)
    )
    result = harness.check(_role_variables(tmp_path))
    assert result.is_successful(), (
        f"check mode must succeed when {expectation}: {failure_report(events)}"
    )
    assert (result.changed_count > 0) is is_change_planned, (
        f"{expectation}: unexpected planned changes {result.changed_count}"
    )
    _assert_dry_run_queried_only_service_state(
        commands(command_log), expectation=expectation
    )


def test_check_mode_handler_reads_state_without_draining_or_verifying(
    tmp_path: Path,
) -> None:
    """A restart notified in check mode is planned, not performed or verified.

    Parameters
    ----------
    tmp_path : Path
        Isolated collection, command fixtures and runner state.
    """
    harness, command_log, events = _activation_harness(
        tmp_path, FixturePool(capacity=None), with_restart_handler=True
    )
    result = harness.check(_role_variables(tmp_path))
    # The fixture journal has no capacity line, so an assert on capacity would
    # fail: success proves the dry run planned the restart instead of verifying.
    assert result.is_successful(), (
        f"a planned restart must not fail a dry run: {failure_report(events)}"
    )
    calls = commands(command_log)
    assert calls, "the notified handler must read the pool"
    # One module read is one `systemctl show --property=...` plus its recheck.
    reads = [call for call in calls if "--property=" in " ".join(call)]
    assert len(reads) == 2, f"the handler must read the pool exactly once: {calls!r}"
    journal = [call for call in calls if call[0] == "journalctl"]
    assert len(journal) == 1, f"a single read, not a verification loop: {calls!r}"
    assert journal[0][-1].startswith("_SYSTEMD_INVOCATION_ID="), journal[0]
    assert all(
        call[1] in {"show", "is-enabled"} for call in calls if call[0] == "systemctl"
    ), f"check mode must not mutate the service: {calls!r}"
    assert not any({"stop", "start", "restart"} & set(call) for call in calls), (
        f"no drain or restart may be requested in check mode: {calls!r}"
    )
    assert not any("--machine=" in argument for call in calls for argument in call), (
        f"no pool user may be stopped or started in check mode: {calls!r}"
    )
    assert not any(call[0] == "systemd_service" for call in calls), calls


@pytest.mark.parametrize(
    ("journal_capacity", "argv", "is_accepted"),
    [
        (None, ("--tokens=4",), True),
        (4, ("--tokens=4",), True),
        (3, ("--tokens=4",), False),
        (4, ("--tokens=3",), False),
        (None, ("--tokens=3",), False),
        (4, (), False),
    ],
    ids=[
        "rotated-journal",
        "matched",
        "journal-disagrees",
        "argv-mismatch",
        "rotated-argv-mismatch",
        "argv-without-tokens",
    ],
)
def test_actual_activation_requires_the_configured_argv_capacity(
    tmp_path: Path,
    journal_capacity: int | None,
    argv: tuple[str, ...],
    is_accepted: bool,
) -> None:
    """Normal activation accepts the command line's capacity, not the journal's.

    Parameters
    ----------
    tmp_path : Path
        Isolated collection, command fixtures and runner state.
    journal_capacity : int or None
        The current invocation's logged capacity, or a readable empty journal.
    argv : tuple[str, ...]
        The arguments of the process reported as the unit's main process.
    is_accepted : bool
        Whether activation must succeed.
    """
    harness, command_log, events = _activation_harness(
        tmp_path, FixturePool(capacity=journal_capacity, argv=argv)
    )
    result = harness.converge(_role_variables(tmp_path))
    assert result.is_successful() == is_accepted, (
        f"journal {journal_capacity} and argv {argv} must give {is_accepted}: "
        f"{result}\n{failure_report(events)}"
    )
    calls = commands(command_log)
    assert any(call[0] == "journalctl" for call in calls), (
        "normal activation must still read the current invocation's journal"
    )
    assert all(
        call[0] == "journalctl" or call[1] in {"show", "is-enabled"} for call in calls
    ), f"the activation fixture must never mutate developer services: {calls!r}"


# weave: run 'weave explain tests/test_guildmaster_check_mode_behaviour.py' for per-hunk detail, 'weave check' to verify your resolution
