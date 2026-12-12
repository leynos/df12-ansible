"""Contracts for the Weave role's user-wide enrolment policy.

These tests inspect the role's task files and evaluate their actual Jinja
expressions with the shipped Ansible tests and filters. They cover the global
Git state the role owns: validating the enrolled extensions, removing legacy
activation, writing the managed enrolment block and probing the effective
result. ``test_weave_driver_registration`` covers the driver registration that
precedes it, and ``test_weave_enrolment_behaviour`` converges the same tasks
against real Git; none executes the driver or proves merge safety.
"""

import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    weave_attributes,
)
from test_weave_role_utils import (
    ATTRIBUTES_TASKS,
    ENROL_NAME,
    LEGACY_TASKS,
    PATH_TASKS,
    ROLE,
    attributes_task,
    legacy_task,
    rendered_block,
    role_variables,
    role_vars,
    validation_passes,
    with_task_vars,
)
from test_yaml_task_utils import (
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

LEGACY_MARKER = "# {mark} ANSIBLE MANAGED BLOCK - weave merge driver"
ENROLMENT_MARKER = "# {mark} ANSIBLE MANAGED BLOCK - weave user-wide enrolment"
ATTRIBUTES_PATH = "{{ weave_global_attributes_path }}"
LEGACY_STAT_NAME = "Inspect the legacy global Git attributes file"
BLOCK_REMOVAL_NAME = "Remove legacy global Weave attributes"
LINE_REMOVAL_NAME = "Remove unmarked legacy Weave activation lines"
# The exact global activation the pre-``v0.5.1`` role wrote, in its original
# order. Unlike the role default it is a literal, so a change to either side
# fails this file rather than silently redefining the historical contract.
HISTORICAL_EXTENSIONS = (
    *("ts", "tsx", "js", "mjs", "cjs", "jsx", "py", "go", "rs", "java"),
    *("c", "h", "cpp", "cc", "cxx", "hpp", "hh", "hxx", "rb", "cs", "php"),
    *("f90", "f95", "f03", "f08", "json", "yaml", "yml", "toml", "md"),
)
# Data, Markdown and lock files stay out of user-wide enrolment (ADR 011). The
# complete refusal list as a literal, so a silent edit to the role's list
# fails this file instead of redefining the policy (ADR 011).
REFUSED_EXTENSIONS = (
    *("csv", "json", "json5", "jsonc", "lock", "markdown", "md", "mdx"),
    *("toml", "xml", "yaml", "yml"),
)


@pytest.mark.parametrize(
    ("extensions", "passes"),
    [
        (["rs"], True),
        (["rs", "py", "c++"], True),
        ([], False),
        ("rs", False),
        (["*.rs"], False),
        (["src/*.rs"], False),
        (["rs py"], False),
        (["rs\n"], False),
        (["RS"], False),
        (["rs", "Py"], False),
        ([""], False),
        (["rs", 3], False),
        *((["rs", refused], False) for refused in REFUSED_EXTENSIONS),
        (["MD"], False),
    ],
)
def test_validation_accepts_only_bare_reviewed_extensions(
    extensions: object, *, passes: bool
) -> None:
    """Enrolment must reject patterns, non-lists and data or Markdown types."""
    assert validation_passes(extensions) is passes, (
        f"validation must treat {extensions!r} as passing={passes}"
    )


def test_defaults_enrol_only_reviewed_source_types() -> None:
    """The conservative default must enrol source code and nothing refused."""
    variables = role_variables()
    enrolled = typ.cast("list[str]", variables["weave_global_merge_extensions"])
    refused = typ.cast("list[str]", variables["weave_global_merge_refused_extensions"])
    assert enrolled == ["rs", "py", "ts", "tsx"], (
        "the default enrolment is a reviewed decision recorded in ADR 011"
    )
    assert refused == list(REFUSED_EXTENSIONS), (
        "data, Markdown and lock files must stay out of user-wide enrolment"
    )
    assert validation_passes(enrolled), "the defaults must pass the role's validation"


def test_refused_extensions_are_role_policy_not_an_operator_default() -> None:
    """Operators tune enrolment, not the data and Markdown exclusion."""
    defaults = load_yaml_mapping(ROLE / "defaults/main.yml")
    assert "weave_global_merge_refused_extensions" not in defaults, (
        "the refusal list must live in vars/main.yml, above inventory precedence"
    )
    assert "weave_global_merge_refused_extensions" in role_vars(), (
        "the refusal list must be declared in vars/main.yml"
    )


def test_legacy_extension_defaults_are_the_historical_activation_block() -> None:
    """The removal list must stay exactly what the pre-migration role enrolled."""
    defaults = load_yaml_mapping(ROLE / "defaults/main.yml")
    assert defaults["weave_legacy_merge_extensions"] == list(HISTORICAL_EXTENSIONS), (
        "The removal list must stay exactly what the pre-migration role enrolled."
    )


def test_legacy_block_removal_targets_only_the_owned_block() -> None:
    """Removal must spare unrelated attributes and skip a missing file."""
    task = legacy_task(BLOCK_REMOVAL_NAME)
    config = task_module(task, "ansible.builtin.blockinfile")
    message = "legacy removal must address only the historical marked block"
    assert config["path"] == ATTRIBUTES_PATH, message
    assert config["marker"] == LEGACY_MARKER, message
    assert config["state"] == "absent", message
    assert config["create"] is False, message
    assert "block" not in config, message
    stat = task_module(legacy_task(LEGACY_STAT_NAME), "ansible.builtin.stat")
    assert stat["path"] == ATTRIBUTES_PATH, "the guard must inspect the legacy path"
    assert task["when"] == "weave_legacy_attributes_stat.stat.exists", (
        "blockinfile fails on a missing path, so removal must be guarded"
    )


def test_enrolment_marker_differs_from_the_removed_legacy_marker() -> None:
    """A shared marker would delete and rewrite the enrolment on every converge."""
    message = "the enrolment block must use its own marker, never the legacy one"
    assert role_vars()["weave_global_attributes_marker"] == ENROLMENT_MARKER, message
    task = attributes_task(ENROL_NAME)
    config = task_module(task, "ansible.builtin.blockinfile")
    assert config["marker"] == "{{ weave_global_attributes_marker }}", message
    assert ENROLMENT_MARKER != LEGACY_MARKER, message


def test_legacy_activation_is_removed_by_one_typed_module_call() -> None:
    """Lost markers must not turn legacy removal into a silent no-op."""
    task = legacy_task(LINE_REMOVAL_NAME)
    config = task_module(task, "df12.agent_configs.weave_attributes_cleanup")
    assert config["path"] == ATTRIBUTES_PATH, "removal must target the legacy file"
    assert config["historical_extensions"] == "{{ weave_legacy_merge_extensions }}", (
        "the module must receive the historical vector from the role"
    )
    assert config["enrolled_extensions"] == "{{ weave_cleanup_enrolled }}", (
        "the module must receive the cleanup-safe enrolment vector"
    )
    assert config["refused_extensions"] == (
        "{{ weave_global_merge_refused_extensions }}"
    ), "the module must receive the refusal vector"
    assert "loop" not in task, (
        "one module call must replace the per-extension Ansible loop"
    )
    assert task["when"] == "weave_legacy_attributes_stat.stat.exists", (
        "the shared stat guard must keep the module off a missing file"
    )


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        pytest.param(["rs", "py"], ["rs", "py"], id="valid-list-is-unchanged"),
        pytest.param({"md": True}, ["md"], id="mapping-enrols-its-keys"),
        pytest.param(["rs", None], ["rs"], id="non-strings-are-dropped"),
        pytest.param("rs", ["rs"], id="bare-string-enrols-itself"),
        pytest.param(3, [], id="scalar-enrols-nothing"),
        pytest.param(None, [], id="null-enrols-nothing"),
    ],
)
def test_cleanup_enrolment_vector_tolerates_an_invalid_inventory_value(
    configured: object, expected: list[str]
) -> None:
    """Cleanup accepts whatever the old Jinja membership test accepted."""
    task = legacy_task(LINE_REMOVAL_NAME)
    context = with_task_vars(task, {"weave_global_merge_extensions": configured})

    assert context["weave_cleanup_enrolled"] == expected, (
        f"unexpected cleanup enrolment vector for {configured!r}"
    )


def _removable(extension: str, enrolled: list[str]) -> bool:
    """Apply the role's vectors to one historical extension, independently."""
    refused = typ.cast(
        "list[str]", role_variables()["weave_global_merge_refused_extensions"]
    )
    expected = extension not in enrolled or extension in refused
    actual = extension in weave_attributes.removable_extensions(
        [extension], enrolled, refused
    )
    assert actual is expected, (
        f"*.{extension} must be removable={expected} for enrolled={enrolled}"
    )
    return actual


@pytest.mark.parametrize(
    "extension", [e for e in HISTORICAL_EXTENSIONS if e in REFUSED_EXTENSIONS]
)
def test_legacy_removal_ignores_an_invalid_refused_enrolment(extension: str) -> None:
    """Removal runs before validation, so refused types must still be removed."""
    assert _removable(extension, ["rs", extension]), (
        f"legacy *.{extension} activation must be removed even if enrolled"
    )


@pytest.mark.parametrize("extension", HISTORICAL_EXTENSIONS)
def test_legacy_line_removal_spares_only_enrolled_extensions(extension: str) -> None:
    """Enrolled legacy lines duplicate the block; the rest must be removed."""
    enrolled = typ.cast("list[str]", role_variables()["weave_global_merge_extensions"])
    assert _removable(extension, enrolled) is (extension not in enrolled), (
        f"*.{extension} legacy removal must run only when it is not enrolled"
    )


def test_enrolment_block_selects_weave_for_each_extension() -> None:
    """The managed block must hold exactly one activation line per extension."""
    config = task_module(attributes_task(ENROL_NAME), "ansible.builtin.blockinfile")
    assert rendered_block(["rs", "py"]) == ["*.rs merge=weave", "*.py merge=weave"], (
        "the block must render one activation line per extension, in order"
    )
    assert config["path"] == ATTRIBUTES_PATH, (
        "enrolment must target the attributes file Git actually reads"
    )
    assert config["create"] is True, "a host without the file must be enrolled"


def test_legacy_removal_and_enrolment_share_one_resolved_path() -> None:
    """A custom ``core.attributesFile`` must be cleaned and enrolled alike."""
    resolve = "Resolve the global Git attributes file"
    for tasks_file in (LEGACY_TASKS, ATTRIBUTES_TASKS):
        imported = find_yaml_task(load_yaml_tasks(tasks_file), resolve)
        assert imported["ansible.builtin.import_tasks"] == "path.yml", (
            f"{tasks_file.name} must resolve the path through path.yml"
        )
    for name in (LEGACY_STAT_NAME, BLOCK_REMOVAL_NAME, LINE_REMOVAL_NAME):
        task = legacy_task(name)
        module = next(v for v in task.values() if isinstance(v, dict) and "path" in v)
        assert module["path"] == ATTRIBUTES_PATH, (
            f"{name} must act on the file Git reads, not a hard-coded default"
        )
    resolved = {typ.cast("str", t["name"]) for t in load_yaml_tasks(PATH_TASKS)}
    assert "Assert the global Git attributes path is absolute" in resolved, (
        "both consumers rely on the shared absolute-path assertion"
    )


def test_enrolment_block_is_the_only_writer_of_weave_activation() -> None:
    """No other task may write a ``merge=weave`` line into the attributes."""
    writers = [
        typ.cast("str", task["name"])
        for path in (LEGACY_TASKS, ATTRIBUTES_TASKS)
        for task in load_yaml_tasks(path)
        for module in task.values()
        if isinstance(module, dict)
        and any("merge=weave" in str(module.get(key, "")) for key in ("line", "block"))
    ]
    assert writers == [ENROL_NAME], f"unexpected Weave activation writers: {writers}"
