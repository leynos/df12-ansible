"""Render the Weave merge-driver command the role records in global Git config.

The role stores the driver as a template rather than a literal so its path can
follow the owner's home directory. A contract test has to render that template
the way Ansible would, and the two Weave test modules that check the recorded
command must render it identically -- otherwise they would be pinning two
different readings of the same role variable.

The renderer lives here rather than in ``test_yaml_task_utils`` because it is
specific to the Weave role's variables and its deliberate autoescape override,
while that module is the generic entry point for parsing and searching task
files.
"""

import shlex
from pathlib import Path

from jinja2 import Environment, StrictUndefined
from test_yaml_task_utils import load_yaml_mapping, task_module_str

# The role variables that name the canonical driver executable the recorded
# command refers to.
WEAVE_ROLE_VARS = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/weave/vars/main.yml"
)


def render_weave_driver_command(task: dict[str, object], *, home: str) -> str:
    """Render the Weave merge-driver command recorded by *task*.

    Parameters
    ----------
    task : dict[str, object]
        The parsed task holding the ``community.general.git_config`` value.
    home : str
        Value substituted for the role's ``ansible_env.HOME``, including in the
        ``weave_driver_path`` role variable the command quotes.

    Returns
    -------
    str
        The shell command Git records as the merge driver.

    Raises
    ------
    AssertionError
        If the task does not carry the expected string value.
    """  # ruff: ignore[docstring-extraneous-exception] - the delegated task
    # reader raises it, which Pydoclint does not trace.
    template = task_module_str(task, "community.general.git_config", "value")
    environment = Environment(autoescape=True, undefined=StrictUndefined)
    environment.filters["quote"] = shlex.quote
    context: dict[str, object] = {"ansible_env": {"HOME": home}}
    driver_path = load_yaml_mapping(WEAVE_ROLE_VARS)["weave_driver_path"]
    assert isinstance(  # ruff: ignore[assert] - test helper assertion
        driver_path, str
    ), "weave_driver_path must be a template string"
    # This is a shell command, not HTML: render the role's unescaped values.
    context["weave_driver_path"] = _render_unescaped(environment, driver_path, context)
    return _render_unescaped(environment, template, context)


def _render_unescaped(
    environment: Environment, template: str, context: dict[str, object]
) -> str:
    """Render *template* with autoescaping disabled for shell text.

    Returns
    -------
    str
        The rendered shell text, with no HTML escaping applied.
    """
    return environment.from_string(
        "{% autoescape false %}" + template + "{% endautoescape %}"
    ).render(**context)
