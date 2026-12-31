"""Role contracts for the opt-in scratch sweep and uv cache prune."""

import typing as typ

import jinja2
import pytest
from scratch_sweep import config
from scratch_sweep_support import APP
from test_yaml_task_utils import load_yaml_mapping, load_yaml_tasks

ROLE = APP.parents[1]
DEFAULTS = load_yaml_mapping(ROLE / "defaults/main.yml")
VARS = load_yaml_mapping(ROLE / "vars/main.yml")


def _render(name: str, **variables: object) -> str:
    """Render."""
    environment = jinja2.Environment(trim_blocks=True, keep_trailing_newline=True)
    environment.filters["bool"] = bool
    source = (ROLE / "templates" / name).read_text(encoding="utf-8")
    return environment.from_string(source).render(DEFAULTS | variables)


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
    assert ('ExecStart="/bin/sweep" --dry-run\n' in text) is dry_run, text


def test_the_units_run_at_idle_priority_and_never_force_the_uv_lock() -> None:
    """The units run at idle priority and never force the uv lock."""
    variables = {
        "rust_cleanup_scratch_sweep_command": "/bin/sweep",
        "rust_cleanup_uv": "/bin/uv",
    }
    sweep = _render("stale-scratch-sweep.service.j2", **variables)
    prune = _render("uv-cache-prune.service.j2", **variables)
    for unit in (sweep, prune):
        assert "IOSchedulingClass=idle" in unit, (
            "the rendered file is missing what it must say"
        )
        assert "Nice=19" in unit, "the rendered file is missing what it must say"
    assert 'ExecStart="/bin/uv" cache prune\n' in prune, (
        "the rendered file is missing what it must say"
    )
    assert "--force" not in prune, "the rendered file is missing what it must say"
    assert "UV_LOCK_TIMEOUT=3600" in prune, (
        "the rendered file is missing what it must say"
    )
