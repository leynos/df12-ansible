"""Role contracts for the opt-in scratch sweep and uv cache prune."""

import operator
import shlex
import typing as typ
from pathlib import Path

import jinja2
import pytest
import yaml
from ansible_runner import interface
from role_harness import RoleHarness, RoleHarnessConfig
from scratch_sweep import config
from scratch_sweep_support import APP
from test_yaml_task_utils import load_yaml_mapping, load_yaml_tasks

ROLE = APP.parents[1]
DEFAULTS = load_yaml_mapping(ROLE / "defaults/main.yml")
VARS = load_yaml_mapping(ROLE / "vars/main.yml")


MARKER = "# Managed by the rust_cleanup Ansible role."
# Every character the shell or systemd would read for itself.
AWKWARD_HOME = '/home/a b%h$HOME"q'


def _render(name: str, **variables: object) -> str:
    """Render one role template as the template module would."""
    environment = jinja2.Environment(
        loader=jinja2.FileSystemLoader(ROLE / "templates"),
        trim_blocks=True,
        keep_trailing_newline=True,
    )
    environment.filters["bool"] = bool
    environment.filters["quote"] = shlex.quote
    return environment.get_template(name).render(DEFAULTS | variables)


def _task(name: str, task: str) -> dict[str, typ.Any]:
    """Return the named task of one of the role's task files."""
    return next(
        dict(found)
        for found in load_yaml_tasks(ROLE / "tasks" / name)
        if found.get("name") == task
    )


def _exec_arguments(unit: str) -> list[str]:
    """Return what the unit's command receives, as systemd would pass it."""
    (line,) = [x for x in unit.splitlines() if x.startswith("ExecStart=")]
    words = shlex.split(line.removeprefix("ExecStart="))
    assert words[:3] == ["/bin/sh", "-c", 'exec "$$@"'], line
    return [word.replace("%%", "%").replace("$$", "$") for word in words[4:]]


@pytest.mark.parametrize(
    "switch",
    ["rust_cleanup_scratch_sweep_enabled", "rust_cleanup_uv_cache_prune_enabled"],
)
def test_each_sweep_is_off_by_default_and_gates_its_tasks(switch: str) -> None:
    """Each sweep is off by default and gates its tasks."""
    assert DEFAULTS[switch] is False, "the switch must default to off and gate one task"
    gated = [
        task
        for task in load_yaml_tasks(ROLE / "tasks/main.yml")
        if task.get("when") == f"{switch} | bool"
    ]
    assert len(gated) == 1, "the switch must default to off and gate one task"


def test_the_installed_files_are_the_whole_package() -> None:
    """The installed files are the whole package."""
    present = sorted(str(path.relative_to(APP)) for path in APP.rglob("*.py"))
    listed = typ.cast("list[str]", VARS["rust_cleanup_scratch_sweep_files"])
    assert sorted(listed) == present, "the sweep did not do what this case requires"


def test_the_rendered_glob_list_is_one_the_command_accepts() -> None:
    """The rendered glob list is one the command accepts."""
    text = _render(
        "stale-scratch-sweep.conf.j2",
        rust_cleanup_scratch_sweep_globs=[{"path": "~/.cache/x-*", "days": 7}],
    )
    assert config.parse(text, "/home/owner") == [
        ("/home/owner/.cache/x-*", 7 * 86_400.0)
    ], "the glob list was not read as written"


@pytest.mark.parametrize("remove_git", [False, True])
def test_the_command_keeps_git_trees_unless_told(remove_git: bool) -> None:
    """The command keeps git trees unless told."""
    text = _render(
        "stale-scratch-sweep.j2",
        rust_cleanup_scratch_sweep_library="/lib",
        rust_cleanup_scratch_sweep_remove_git=remove_git,
        rust_cleanup_home="/home/owner",
    )
    assert ("--remove-git" in text) is remove_git, (
        "the rendered file is missing what it must say"
    )
    assert "/usr/bin/python3 -I -B" in text, (
        "the rendered file is missing what it must say"
    )


@pytest.mark.parametrize("dry_run", [False, True])
def test_the_timer_only_reports_when_asked_to(dry_run: bool) -> None:
    """The service passes --dry-run exactly when the role says so."""
    text = _render(
        "stale-scratch-sweep.service.j2",
        rust_cleanup_scratch_sweep_command="/bin/sweep",
        rust_cleanup_scratch_sweep_dry_run=dry_run,
    )
    expected = ["/bin/sweep", *(["--dry-run"] if dry_run else [])]
    assert _exec_arguments(text) == expected, text


def test_the_units_run_at_idle_priority_and_never_force_the_uv_lock() -> None:
    """The units run at idle priority and never force the uv lock."""
    variables = {
        "rust_cleanup_scratch_sweep_command": "/bin/sweep",
        "rust_cleanup_uv": "/bin/uv",
    }
    sweep = _render("stale-scratch-sweep.service.j2", **variables)
    prune = _render("uv-cache-prune.service.j2", **variables)
    for unit in (sweep, prune):
        assert "IOSchedulingClass=idle" in unit, "the unit must idle its I/O"
        assert "Nice=19" in unit, "the unit must idle its processor use"
    assert _exec_arguments(prune) == ["/bin/uv", "cache", "prune"], prune
    assert "UV_LOCK_TIMEOUT=3600" in prune, "the prune must wait for the lock"


def test_paths_reach_the_units_and_the_command_unaltered() -> None:
    """A home holding spaces or expansion characters is only ever text."""
    command = f"{AWKWARD_HOME}/.local/bin/stale-scratch-sweep"
    uv = f"{AWKWARD_HOME}/.local/bin/uv"
    sweep = _render(
        "stale-scratch-sweep.service.j2", rust_cleanup_scratch_sweep_command=command
    )
    prune = _render("uv-cache-prune.service.j2", rust_cleanup_uv=uv)
    assert _exec_arguments(sweep) == [command], sweep
    assert _exec_arguments(prune) == [uv, "cache", "prune"], prune
    wrapper = _render(
        "stale-scratch-sweep.j2",
        rust_cleanup_scratch_sweep_library=f"{AWKWARD_HOME}/lib",
        rust_cleanup_home=AWKWARD_HOME,
    )
    words = shlex.split(wrapper.splitlines()[-1])
    assert words[4] == f"{AWKWARD_HOME}/lib", wrapper
    assert words[6] == f"{AWKWARD_HOME}/.config/stale-scratch-sweep.conf", wrapper


@pytest.mark.parametrize(
    "template",
    [
        "stale-scratch-sweep.service.j2",
        "stale-scratch-sweep.timer.j2",
        "uv-cache-prune.service.j2",
        "uv-cache-prune.timer.j2",
        "stale-scratch-sweep.j2",
        "stale-scratch-sweep.conf.j2",
    ],
)
def test_everything_installed_carries_the_marker(template: str) -> None:
    """Removal knows the role's files by this line."""
    text = _render(
        template,
        rust_cleanup_scratch_sweep_command="/bin/sweep",
        rust_cleanup_scratch_sweep_library="/lib",
        rust_cleanup_home="/home/owner",
        rust_cleanup_uv="/bin/uv",
    )
    assert MARKER in text.splitlines()[:2], text


def test_removal_takes_only_files_that_carry_the_marker() -> None:
    """A unit installed by hand under the same name is left alone."""
    finds = [
        task["ansible.builtin.find"]
        for name in ("user_timer_removal.yml", "scratch_sweep_removal.yml")
        for task in load_yaml_tasks(ROLE / "tasks" / name)
        if "ansible.builtin.find" in task
    ]
    assert len(finds) == 2, finds
    for find in finds:
        find = typ.cast("dict[str, str]", find)
        assert find["contains"] == rf"^{MARKER[:-1]}\.$", find["contains"]
        assert find["file_type"] == "file", "a masked unit is not the role's"


@pytest.mark.parametrize(
    ("version", "accepted"),
    [("uv 0.9.4 (x)", True), ("uv 0.13.7", True), ("uv 0.9.3 (x)", False)],
)
def test_the_prune_requires_a_uv_that_waits_for_the_lock(
    version: str, accepted: bool
) -> None:
    """An older uv ignores the lock timeout and gives up after five minutes."""
    task = _task("sweep_preflight.yml", "Require a uv that waits for the lock")
    (condition,) = task["ansible.builtin.assert"]["that"]
    environment = jinja2.Environment()
    compare = {">=": operator.ge, ">": operator.gt}

    def version_test(have: str, want: str, op: str) -> bool:
        """Compare dotted versions as Ansible's ``version`` test does."""
        return compare[op](
            tuple(map(int, have.split("."))), tuple(map(int, want.split(".")))
        )

    typ.cast("dict[str, object]", environment.tests)["version"] = version_test
    result = environment.compile_expression(condition)(
        rust_cleanup_uv_version={"stdout": version}
    )
    assert result is accepted, condition


@pytest.mark.parametrize(
    ("identity", "accepted"), [("uid=0(root)", False), ("uid=1000(o)", True)]
)
def test_the_sweep_is_refused_for_root_before_anything_is_written(
    identity: str, accepted: bool
) -> None:
    """The command refuses root, so the role does first, and says why."""
    task = _task("sweep_preflight.yml", "Refuse a sweep as root")
    (condition,) = task["ansible.builtin.assert"]["that"]
    result = jinja2.Environment().compile_expression(condition)(
        rust_cleanup_account={"stdout": identity}
    )
    assert result is accepted, condition
    message = task["ansible.builtin.assert"]["fail_msg"]
    assert "rust_cleanup_scratch_sweep_enabled" in message, message
    assert "rust_cleanup_account.stdout" in message, message
    order = [x.get("name") for x in load_yaml_tasks(ROLE / "tasks/install.yml")]
    assert order[:2] == [
        "Require a pinned rust-cleanup package source",
        "Check what the sweep and the prune need",
    ], order


@pytest.mark.parametrize(
    ("identity", "accepted"), [("uid=0(root)", False), ("uid=1000(owner)", True)]
)
def test_the_role_stops_at_the_preflight_for_root(
    tmp_path: Path, identity: str, accepted: bool
) -> None:
    """The real tasks run, with the account's identity stood in."""
    collections = tmp_path / "ansible_collections"
    role = collections / "dev_env_rocky_tests/role_harness/roles/preflight_fixture"
    (role / "tasks").mkdir(parents=True)
    tasks = (ROLE / "tasks/sweep_preflight.yml").read_text(encoding="utf-8")
    assert "argv: [id]" in tasks, "the identity command is not where it was"
    (role / "tasks/main.yml").write_text(
        tasks.replace("argv: [id]", f'argv: [echo, "{identity}"]'), encoding="utf-8"
    )
    harness = RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.preflight_fixture",
        config=RoleHarnessConfig(
            collections_path=collections,
            repo_root=tmp_path,
            runner_run=interface.run,
        ),
    )
    result = harness.converge({
        "rust_cleanup_scratch_sweep_enabled": True,
        "rust_cleanup_uv_cache_prune_enabled": False,
        "rust_cleanup_uv": "/bin/false",
    })
    assert result.is_successful() is accepted, result


def test_every_molecule_play_applying_the_role_loads_the_shared_variables() -> None:
    """A play without them would undo what converge installed."""
    scenario = ROLE / "molecule" / "rocky10"
    plays = [
        (path.name, play)
        for path in sorted(scenario.glob("*.yml"))
        if isinstance(document := yaml.safe_load(path.read_text()), list)
        for play in document
        if "roles" in play
    ]
    assert len(plays) >= 7, [name for name, _ in plays]
    missing = [
        name for name, play in plays if play.get("vars_files") != ["managed-vars.yml"]
    ]
    assert not missing, missing
    shared = yaml.safe_load((scenario / "managed-vars.yml").read_text())
    assert shared == {"rust_cleanup_uv_cache_prune_enabled": True}, shared
