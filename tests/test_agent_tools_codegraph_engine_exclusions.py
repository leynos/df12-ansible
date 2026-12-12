"""Contract and property tests for the CodeGraph engine index exclusions.

``agent_tools_codegraph_daemon_exclude_dirs`` renders one bare
``--exclude <name>`` argument per entry into the engine unit's ``ExecStart``.
Because the names are not quoted, the role's validation is the only barrier
against a value systemd would split, expand or read as a flag. The property
test evaluates the role's own validation expressions against an independent
model of safe directory names, and the contract tests pin where the gate runs
and what the decision record reports.
"""

import re
import string
import typing as typ

import jinja2
from codegraph_daemon_expression_utils import daemon_tasks, evaluate
from codegraph_daemon_unit_utils import exec_start_arguments
from codegraph_engine_unit_render import AGENT_TOOLS_DEFAULTS, rendered_unit
from hypothesis import given, settings
from hypothesis import strategies as st
from test_yaml_task_utils import find_yaml_task, iter_yaml_tasks, load_yaml_mapping

MANAGED_CONDITION = "agent_tools_manage_codegraph_daemon | bool"
UNIT_TASK = "Install the CodeGraph engine system unit"
REPORT_TASK = "Report CodeGraph engine service decision"
EXCLUDE_VARIABLE = "agent_tools_codegraph_daemon_exclude_dirs"
MANAGE_VARIABLE = "agent_tools_manage_codegraph_daemon"
EXCLUDE_TASK = "Verify CodeGraph engine index exclusions"
# Modules that read or compute only: nothing before the gate may touch the host.
# Modules that read or compute without touching the host. `getent` only reads
# the identity database, and `meta: end_host` only ends a dry run early.
PRE_GATE_MODULES = frozenset({
    "ansible.builtin.set_fact",
    "ansible.builtin.assert",
    "ansible.builtin.debug",
    "ansible.builtin.getent",
    "ansible.builtin.meta",
})
SAFE_CHARACTERS = frozenset(string.ascii_letters + string.digits + "._-")
RECORD_FIELD = re.compile(r"exclude_dirs=\{\{ (?P<expression>.*?) \}\}")


def _exclude_expressions() -> list[str]:
    """Return the role's index-exclusion validation expressions."""
    task = find_yaml_task(daemon_tasks(), EXCLUDE_TASK)
    args = typ.cast("dict[str, object]", task["ansible.builtin.assert"])
    return typ.cast("list[str]", args["that"])


def _accepts(value: object) -> bool:
    """Return whether every role expression accepts *value*.

    Ansible's ``assert`` stops at the first false condition, so later
    expressions never see a value an earlier one rejected; ``all`` over a
    generator keeps that short-circuit.
    """
    return all(
        evaluate(expression, **{EXCLUDE_VARIABLE: value})
        for expression in _exclude_expressions()
    )


def _is_safe_name(entry: object) -> bool:
    """Return whether *entry* is a directory name systemd passes unchanged."""
    return (
        isinstance(entry, str)
        and bool(entry)
        and set(entry) <= SAFE_CHARACTERS
        and not entry.startswith("-")
        and entry not in {".", ".."}
    )


def _model_accepts(value: object) -> bool:
    """Return whether *value* is a list of safe directory names."""
    return isinstance(value, list) and all(_is_safe_name(entry) for entry in value)


def _entries() -> st.SearchStrategy[object]:
    """Return list entries spanning safe, boundary and hostile names."""
    return st.one_of(
        st.text(alphabet="".join(sorted(SAFE_CHARACTERS)), max_size=6),
        st.text(max_size=6),
        st.sampled_from((
            ".",
            "..",
            "-x",
            "target",
            ".venv",
            "%h",
            "$HOME",
            "a b",
            "a/b",
            "x\n",
        )),
        st.integers(),
        st.none(),
    )


def _candidates() -> st.SearchStrategy[object]:
    """Return exclusion-list inputs, including non-list shapes."""
    return st.one_of(
        st.lists(_entries(), max_size=4),
        st.text(max_size=6),
        st.dictionaries(st.text(max_size=3), st.booleans(), max_size=2),
        st.integers(),
    )


def _record(**variables: object) -> str:
    """Render the ``exclude_dirs`` field of the verbosity-1 decision record."""
    task = find_yaml_task(daemon_tasks(), REPORT_TASK)
    args = typ.cast("dict[str, str]", task["ansible.builtin.debug"])
    match = RECORD_FIELD.search(args["msg"])
    assert match, "the decision record must carry an exclude_dirs field"
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=True)
    # Ansible's `bool` filter is not a Jinja built-in.
    environment.filters["bool"] = bool
    return environment.from_string("{{ " + match["expression"] + " }}").render(
        **variables
    )


@given(value=_candidates())
@settings(max_examples=300)
def test_exclusion_validation_accepts_exactly_safe_name_lists(value: object) -> None:
    """The gate must accept exactly lists of bare, safe directory names.

    An entry outside the character set could split an argument, expand a
    systemd specifier or variable, or name a path rather than a basename; a
    leading ``-`` would read as a flag; and ``.`` or ``..`` would name no real
    basename. The property passes when the role's expressions agree with that
    model for every generated value.

    """
    assert _accepts(value) is _model_accepts(value), (
        f"exclusion validation disagrees with the safe-name model for {value!r}"
    )


def test_exclusions_are_validated_before_any_host_write() -> None:
    """Protect the ordering and ownership guard of the exclusion validation.

    The gate must run only while the role owns the engine and before every
    task that could write to the host, so an unsafe name fails before
    anything changes. The test passes when only reading and computing tasks
    precede the gate, and the gate precedes the unit install.

    """
    tasks = daemon_tasks()
    names = [task.get("name") for task in tasks]
    gate = find_yaml_task(tasks, EXCLUDE_TASK)
    earlier = tasks[: names.index(EXCLUDE_TASK)]
    # Nested tasks are inspected too, so a block cannot hide a writer.
    writers = [
        task.get("name")
        for task in iter_yaml_tasks(earlier)
        if not PRE_GATE_MODULES & set(task) and "block" not in task
    ]

    assert names.index(EXCLUDE_TASK) < names.index(UNIT_TASK), (
        "the exclusions must be validated before the unit is written"
    )
    assert not writers, f"tasks before the gate must not touch the host: {writers!r}"
    assert gate["when"] == MANAGED_CONDITION, (
        "the exclusions must be validated only while the role owns the engine"
    )


def test_decision_record_lists_the_managed_exclusions() -> None:
    """Protect the operator-facing record of the configured exclusions.

    The verbosity-1 record is how an operator diagnoses which names a host
    passes to the engine, so it must join the configured list with commas, in
    list order, and carry an empty value for an empty list. The test passes
    when both renderings match exactly.

    """
    names = ["target", ".uv-cache", "generated-out"]
    listed = _record(**{EXCLUDE_VARIABLE: names, MANAGE_VARIABLE: True})
    emptied = _record(**{EXCLUDE_VARIABLE: [], MANAGE_VARIABLE: True})

    assert listed == ",".join(names), (
        f"the record must join the managed exclusions in order; got {listed!r}"
    )
    assert not emptied, f"an empty list must record an empty value; got {emptied!r}"


def test_codegraph_unit_passes_each_exclusion_in_order() -> None:
    """Require one ``--exclude`` argument per configured directory name.

    The default list must reach the engine as ``--exclude <name>`` pairs in
    list order after the serve arguments, an override must replace the whole
    list, and an empty list must render no ``--exclude`` argument at all. The
    test passes when the joined ``ExecStart`` vector ends with exactly those
    pairs.

    """
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    names = typ.cast("list[str]", defaults[EXCLUDE_VARIABLE])
    override = ["target", "generated-out"]
    serve = ["--serve", "--socket", "/run/codegraph/cg-engine.sock"]

    def pairs(entries: list[str]) -> list[str]:
        """Return the ``--exclude`` argument pairs for *entries*."""
        return [arg for name in entries for arg in ("--exclude", name)]

    default_argv = exec_start_arguments(rendered_unit("x86_64"))
    override_argv = exec_start_arguments(rendered_unit("x86_64", exclude_dirs=override))
    empty_argv = exec_start_arguments(rendered_unit("x86_64", exclude_dirs=[]))

    assert default_argv[1:] == serve + pairs(names), (
        f"the default unit must pass every exclusion in order; got {default_argv!r}"
    )
    assert override_argv[1:] == serve + pairs(override), (
        f"an override must replace the whole list; got {override_argv!r}"
    )
    assert empty_argv[1:] == serve, (
        f"an empty list must render no --exclude argument; got {empty_argv!r}"
    )
