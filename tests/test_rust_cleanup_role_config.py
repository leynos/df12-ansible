"""Rendered contract tests for the rust_cleanup role's scan-root configuration.

The role writes only ``scan.roots`` and only when management is opted in, so
these tests pin the opt-in default, the XDG path resolution and the in-place
edit that leaves an operator's retention tables alone.
:mod:`rust_cleanup_role_support` renders the defaults and runs the collection
``toml_file`` module, so this module states only what the role must do.
"""

import tomllib
import typing as typ
from pathlib import Path

from rust_cleanup_role_support import (
    CONFIG_PATH,
    ROLE,
    resolved_defaults,
    run_toml_file,
)
from test_yaml_task_utils import (
    YamlTask,
    iter_yaml_tasks,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

CONFIG_TASKS = ROLE / "tasks/config.yml"

# The roots rust-cleanup sweeps when nothing configures them; a managed list
# must not diverge from that fallback without saying so.
FIVE_ROOTS = [
    "~/.lody/repos",
    "~/Projects",
    "~/scratch",
    "~/worktrees",
    "~/work",
]


def _declared_options() -> dict[str, dict[str, object]]:
    """Return the ``main`` entry point's options from the argument spec."""
    document = load_yaml_mapping(ROLE / "meta/argument_specs.yml")
    entry_points = typ.cast("dict[str, object]", document["argument_specs"])
    main = typ.cast("dict[str, dict[str, object]]", entry_points["main"])
    return typ.cast("dict[str, dict[str, object]]", main["options"])


def _tasks_that_remove(tasks: list[YamlTask]) -> list[YamlTask]:
    """Return tasks whose module arguments ask for ``state: absent``."""
    return [
        task
        for task in iter_yaml_tasks(tasks)
        if any(
            isinstance(value, dict) and value.get("state") == "absent"
            for value in task.values()
        )
    ]


def test_tasks_that_remove_are_found_by_their_arguments() -> None:
    """A removal is recognised from the module arguments, not from ``when``.

    The role's forbearance from deletion cannot be established by reading task
    conditions: every condition here names only the opt-in flag, so a task
    carrying ``state: absent`` would slip past a text search. This pins the
    helper on both shapes a removal could take — a bare module key and a
    ``block``-nested task — so the assertion it feeds cannot quietly become
    vacuous again.
    """
    nested = {"block": [{"ansible.builtin.file": {"path": "/p", "state": "absent"}}]}
    tasks: list[YamlTask] = [
        {"ansible.builtin.file": {"path": "/p", "state": "absent"}},
        {"df12.agent_configs.toml_file": {"key": "scan.roots", "state": "present"}},
        {"when": "rust_cleanup_manage_scan_roots | bool"},
        nested,
    ]

    assert _tasks_that_remove(tasks) == [tasks[0], nested["block"][0]], (
        "a removal was not recognised from its module arguments"
    )


def test_defaults_opt_out_of_managing_scan_roots() -> None:
    """The shipped default leaves a user-owned root list alone."""
    defaults = load_yaml_mapping(ROLE / "defaults/main.yml")
    variables = resolved_defaults(defaults)

    assert variables["rust_cleanup_manage_scan_roots"] is False, (
        "managing scan roots must be opt-in"
    )
    assert variables["rust_cleanup_scan_roots"] == FIVE_ROOTS, (
        "the shipped root list must name both built-in defaults"
    )
    assert str(variables["rust_cleanup_config_path"]) == CONFIG_PATH, (
        "the config path drifted from the XDG location"
    )


def test_config_path_ignores_a_relative_xdg_override() -> None:
    """A relative override is not resolved against wherever the role ran."""
    defaults = load_yaml_mapping(ROLE / "defaults/main.yml")
    variables = resolved_defaults(defaults, xdg_config_home="relative/config")
    assert str(variables["rust_cleanup_config_path"]) == CONFIG_PATH, (
        "a relative XDG_CONFIG_HOME must be ignored"
    )

    absolute = resolved_defaults(defaults, xdg_config_home="/srv/xdg")
    assert str(absolute["rust_cleanup_config_path"]) == (
        "/srv/xdg/rust-cleanup/config.toml"
    ), "an absolute XDG_CONFIG_HOME must relocate the configuration"


def test_config_path_renders_without_gathered_facts() -> None:
    """The role must render before facts exist, as its harness runs it.

    Without ``ansible_env`` the home default falls back to the documented ``~``
    rather than raising, so the role still produces a path. This test pins that
    fallback so a future default that hard-depends on facts is caught here
    rather than at converge time.
    """
    defaults = load_yaml_mapping(ROLE / "defaults/main.yml")
    variables = resolved_defaults(defaults, gathered=False)

    assert str(variables["rust_cleanup_config_path"]) == (
        "~/.config/rust-cleanup/config.toml"
    ), "an unfact-gathered render must fall back to home rather than fail"


def test_argument_specs_declare_each_default_and_match_it() -> None:
    """The public schema names every default and agrees with its value.

    An undeclared option is invisible to callers browsing the schema, and a
    documented default that disagrees with ``defaults/main.yml`` is worse than
    none: Ansible still uses the file, so the schema would describe a host
    that never exists.
    """
    defaults = load_yaml_mapping(ROLE / "defaults/main.yml")
    options = _declared_options()

    undeclared = set(defaults) - set(options)
    assert not undeclared, f"defaults missing from the argument spec: {undeclared}"
    for name, option in options.items():
        if "default" not in option:
            continue
        assert name in defaults, (
            f"the documented default for {name} has no role default"
        )
        assert option["default"] == defaults[name], (
            f"the documented default for {name} disagrees with defaults/main.yml"
        )


def test_config_tasks_manage_only_the_root_list_opt_in() -> None:
    """The role writes ``scan.roots`` and nothing else, only when asked."""
    tasks = load_yaml_tasks(CONFIG_TASKS)
    writers = [
        task
        for task in iter_yaml_tasks(tasks)
        if "df12.agent_configs.toml_file" in task
    ]

    assert len(writers) == 1, "the role must write the configuration in one task"
    writer = writers[0]
    arguments = task_module(writer, "df12.agent_configs.toml_file")
    assert arguments["key"] == "scan.roots", "the role must manage only scan.roots"
    assert arguments["state"] == "present", (
        "the role must never delete an operator-owned root list"
    )
    assert arguments["path"] == "{{ rust_cleanup_config_path }}", (
        "the task must write the path the service reads"
    )
    assert arguments["value"] == "{{ rust_cleanup_scan_roots }}", (
        "the task must write the configured root list"
    )
    opt_in = "rust_cleanup_manage_scan_roots | bool"
    for task in iter_yaml_tasks(tasks):
        condition = task.get("when")
        assert condition in (opt_in, [opt_in]), (
            f"task {task.get('name')!r} is not opt-in: {condition!r}"
        )
    assert "rust_cleanup_config_mode" in str(arguments.get("mode")), (
        "the managed file needs an explicit mode"
    )
    assert not _tasks_that_remove(tasks), "no task may switch the configuration off"


def test_managing_roots_replaces_the_array_and_keeps_retention(
    tmp_path: Path,
) -> None:
    """A managed root list replaces the array without touching retention.

    This is the contract the role depends on: operators keep their retention
    tables, so the role must not rewrite the file wholesale, and a second run
    must not report a change.
    """
    path = tmp_path / "config.toml"
    path.write_text(
        '[cleanup.normal]\nstale_after = "7d"\n\n'
        '[cleanup.pressure]\nenter_percent = 85\nstale_after = "2h"\n\n'
        '[cleanup.critical]\nenter_percent = 95\nstale_after = "30m"\n\n'
        '[scan]\nroots = ["/old/only"]\n',
        encoding="utf-8",
    )
    arguments: dict[str, object] = {
        "path": str(path),
        "key": "scan.roots",
        "value": FIVE_ROOTS,
        "state": "present",
        "mode": "0644",
    }

    first = run_toml_file(arguments)
    assert first["changed"] is True, "the differing root list was not written"

    document = tomllib.loads(path.read_text(encoding="utf-8"))
    assert document["scan"]["roots"] == FIVE_ROOTS, (
        f"the root array was not replaced: {document['scan']!r}"
    )
    assert document["cleanup"]["normal"] == {"stale_after": "7d"}, (
        f"[cleanup.normal] was not preserved: {document['cleanup']!r}"
    )
    assert document["cleanup"]["pressure"] == {
        "enter_percent": 85,
        "stale_after": "2h",
    }, f"[cleanup.pressure] was not preserved: {document['cleanup']!r}"
    assert document["cleanup"]["critical"] == {
        "enter_percent": 95,
        "stale_after": "30m",
    }, f"[cleanup.critical] was not preserved: {document['cleanup']!r}"
    assert path.stat().st_mode & 0o777 == 0o644, "the managed mode was not applied"

    second = run_toml_file(arguments)
    assert second["changed"] is False, "a repeated run reported a change"
