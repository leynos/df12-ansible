"""Render the CodeGraph engine's system unit with plain Jinja in tests.

The snapshot suite and the exclusion suite both need the unit exactly as the
role's ``copy`` task would write it, so they share this renderer instead of
each rebuilding the staging-path facts. Rendering uses Jinja's native
environment with Ansible's ``bool`` and ``dirname`` filters stubbed, which is
enough for the unit body; Ansible's own templating is exercised by Molecule.
"""

import posixpath
import typing as typ

from conftest import REPO_ROOT
from jinja2.nativetypes import NativeEnvironment
from test_yaml_task_utils import find_yaml_task, load_yaml_mapping, load_yaml_tasks

CODEGRAPH_ENGINE_TASKS = REPO_ROOT / (
    "ansible/ansible_collections/df12/workstation/roles/agent_tools"
    "/tasks/codegraph_engine.yml"
)
AGENT_TOOLS_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/defaults/main.yml"
)
AGENT_TOOLS_CONSTANTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/vars/main.yml"
)
CODEGRAPH_PATHS_TASK = "Derive the CodeGraph engine staging paths"
CODEGRAPH_UNIT_TASK = "Install the CodeGraph engine system unit"
UNIT_OWNER_HOME = "/home/operator"
UNIT_STORAGE_ROOT = "/srv/shared-lody"

_ENVIRONMENT = NativeEnvironment()
# The unit gates its mount dependency on Ansible's `bool` filter; every value
# the tests pass is already a Python bool.
_ENVIRONMENT.filters["bool"] = bool
_ENVIRONMENT.filters["dirname"] = posixpath.dirname


def render(value: object, variables: dict[str, object]) -> object:
    """Render one role value with Ansible-like native Jinja semantics.

    Parameters
    ----------
    value
        A role value; anything but a string is returned unchanged.
    variables
        The variables the template reads.

    Returns
    -------
    object
        The rendered value.
    """
    if not isinstance(value, str):
        return value
    return _ENVIRONMENT.from_string(value).render(variables)


def task_value(task_name: str, module: str) -> dict[str, object]:
    """Return one engine task's module arguments.

    Parameters
    ----------
    task_name
        Name of a task in ``codegraph_engine.yml``.
    module
        Fully qualified module key whose arguments are wanted.

    Returns
    -------
    dict[str, object]
        The task's arguments for *module*.
    """
    task = find_yaml_task(load_yaml_tasks(CODEGRAPH_ENGINE_TASKS), task_name)
    return typ.cast("dict[str, object]", task[module])


def normalized(rendered: object) -> str:
    """Strip trailing whitespace from each line of rendered text.

    Parameters
    ----------
    rendered
        Rendered text.

    Returns
    -------
    str
        The text with trailing whitespace removed from every line.
    """
    return "\n".join(line.rstrip() for line in typ.cast("str", rendered).splitlines())


def rendered_unit(
    architecture: str,
    *,
    shared_storage: bool = True,
    exclude_dirs: list[str] | None = None,
) -> str:
    """Return the engine's system unit for *architecture* and *exclude_dirs*.

    Parameters
    ----------
    architecture
        Host architecture fact, such as ``x86_64`` or ``aarch64``.
    shared_storage
        Whether shared Lody storage is enabled.
    exclude_dirs
        Index exclusions; ``None`` keeps the role default list.

    Returns
    -------
    str
        The unit body with trailing whitespace stripped.
    """
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    variables: dict[str, object] = {
        **defaults,
        **load_yaml_mapping(AGENT_TOOLS_CONSTANTS),
        "ansible_architecture": architecture,
        "agent_tools_home": UNIT_OWNER_HOME,
        "agent_tools_lody_shared_storage_root": UNIT_STORAGE_ROOT,
        "agent_tools_lody_shared_storage_enabled": shared_storage,
    }
    if exclude_dirs is not None:
        variables["agent_tools_codegraph_daemon_exclude_dirs"] = exclude_dirs
    variables["agent_tools_codegraph_daemon_binary_arch"] = render(
        defaults["agent_tools_codegraph_daemon_binary_arch"], variables
    )
    paths = task_value(CODEGRAPH_PATHS_TASK, "ansible.builtin.set_fact")
    variables.update({
        name: render(value, variables)
        for name, value in paths.items()
        if name.startswith("agent_tools_")
    })
    copy_args = task_value(CODEGRAPH_UNIT_TASK, "ansible.builtin.copy")
    return normalized(render(copy_args["content"], variables))
