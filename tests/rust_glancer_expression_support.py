"""Render the role's ``set_fact`` expressions, so tests can check what they decide.

The displacement record and the rollback are Jinja expressions inside task
files. Rendering the production expression against chosen inputs tests the
decision itself, not the words it is written in.
"""

from __future__ import annotations

import ast
import base64
import json
import typing as typ
from pathlib import Path

import jinja2
from ansible.plugins.filter.core import FilterModule
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks, task_module

if typ.TYPE_CHECKING:
    import collections.abc as cabc

ROLE = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/rust_glancer"
)
ANALYZER_PLUGINS = [
    "rust-analyzer-lsp@claude-plugins-official",
    "rust-analyzer-lsp@anthropic-plugin-directory",
]
GLANCER = "rust-glancer-lsp@df12-local-lsp"


def _environment() -> jinja2.Environment:
    """Build a Jinja environment with the filters Ansible adds.

    Returns
    -------
    jinja2.Environment
        A strict environment, so a misspelt variable fails the test.
    """
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)  # ruff: ignore[jinja2-autoescape-false] - renders no HTML
    environment.filters.update(FilterModule().filters())
    return environment


def render_fact(
    task_file: str, task_name: str, fact: str, context: cabc.Mapping[str, typ.Any]
) -> typ.Any:  # ruff: ignore[any-type] - a fact is whatever the expression builds
    """Render one ``set_fact`` expression from a role task file.

    Parameters
    ----------
    task_file : str
        The task file under the role's ``tasks`` directory.
    task_name : str
        The task's name.
    fact : str
        The fact the task sets.
    context : dict[str, Any]
        The variables the expression reads.

    Returns
    -------
    Any
        The value, as Ansible would read the rendered text back; the text itself
        when it is not a literal.
    """
    task = find_yaml_task(load_yaml_tasks(ROLE / "tasks" / task_file), task_name)
    template = str(task_module(task, "ansible.builtin.set_fact")[fact])
    rendered = _environment().from_string(template).render(**context).strip()
    try:
        return ast.literal_eval(rendered)
    except (ValueError, SyntaxError):
        return rendered  # A bare string, such as a digest, is not a literal.


def slurped(document: object) -> dict[str, str]:
    """Wrap *document* the way ``slurp`` returns a file.

    Parameters
    ----------
    document : object
        A JSON document.

    Returns
    -------
    dict[str, str]
        A mapping with the base64 ``content``.
    """
    return {"content": base64.b64encode(json.dumps(document).encode()).decode()}


def plugin_states(values: cabc.Mapping[str, object]) -> dict[str, str]:
    """Work out the state of each plugin entry with the role's own task.

    Parameters
    ----------
    values : dict[str, object]
        The ``enabledPlugins`` map as the user wrote it.

    Returns
    -------
    dict[str, str]
        ``absent``, ``disabled`` or ``enabled`` for each plugin.
    """
    return render_fact(
        "settings_read.yml",
        "Record the state of every plugin entry",
        "rust_glancer_plugin_states",
        {"rust_glancer_settings": {"enabledPlugins": values}},
    )


def displacement_record(
    values: cabc.Mapping[str, object], record: cabc.Mapping[str, object] | None
) -> dict[str, object]:
    """Work out the record the role keeps after a displacement.

    Parameters
    ----------
    values : dict[str, object]
        The ``enabledPlugins`` map as the user wrote it.
    record : dict[str, object] | None
        The record already on disk, or None when there is none.

    Returns
    -------
    dict[str, object]
        The record to write.
    """
    states = plugin_states(values)
    displaced = render_fact(
        "displaced.yml",
        "Work out which plugin entries to switch off",
        "rust_glancer_displaced",
        {
            "rust_glancer_rust_analyzer_plugins": ANALYZER_PLUGINS,
            "rust_glancer_rust_plugins": {"serving_rust": sorted(values)},
            "rust_glancer_plugin_id": GLANCER,
            "rust_glancer_plugin_states": states,
            "rust_glancer_plugin_values": values,
        },
    )
    return render_fact(
        "displaced.yml",
        "Work out the record to keep",
        "rust_glancer_record_after",
        {
            "rust_glancer_displaced": displaced,
            "rust_glancer_record_stat": {"stat": {"exists": record is not None}},
            "rust_glancer_record_slurp": slurped(record or {}),
        },
    )


def rollback_plan(
    values: cabc.Mapping[str, object], record: cabc.Mapping[str, object]
) -> list[dict[str, object]]:
    """Work out what a rollback restores.

    Parameters
    ----------
    values : dict[str, object]
        The ``enabledPlugins`` map as it reads now.
    record : dict[str, object]
        The record of what the role switched off.

    Returns
    -------
    list[dict[str, object]]
        The entries to restore, each with its ``id``, ``before`` and ``value``.
    """
    return render_fact(
        "rollback.yml",
        "Work out which entries to restore",
        "rust_glancer_restore",
        {
            "rust_glancer_plugin_states": plugin_states(values),
            "rust_glancer_record_stat": {"stat": {"exists": True}},
            "rust_glancer_record_slurp": slurped(record),
        },
    )
