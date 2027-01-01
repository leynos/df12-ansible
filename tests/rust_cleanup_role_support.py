"""Rendering and defaults resolution for the ``rust_cleanup`` role contracts.

Templates are rendered with autoescaping disabled to match
``ansible.builtin.template``, so the rendered text equals what a converged host
writes. Ansible's ``bool`` filter is registered because the service template
uses it and Jinja does not ship it.

Ansible ships its own ``AnsibleUndefined``: unlike Jinja's strict handling,
reading an attribute of it yields the same undefined value instead of raising.
That is what lets a default such as ``ansible_env.HOME | default('~')`` render
its fallback on a host whose facts are not gathered. Rendering an undefined
value into output still raises, so a forgotten variable is not silently
accepted.

The module also runs the collection's ``toml_file`` module in process, so the
role contract can assert what the managed configuration file ends up holding.
"""

from __future__ import annotations

import shlex
import typing as typ
from pathlib import Path

import pytest
from ansible.plugins.filter.core import FilterModule, regex_escape
from ansible.plugins.test.core import match, search
from ansible_collections.df12.agent_configs.plugins.modules import toml_file
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from jinja2 import Environment, FileSystemLoader, StrictUndefined

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/rust_cleanup"

# A representative converged value for the entrypoint the role installs. The
# production default is itself a Jinja expression, so a rendered literal is what
# the template sees on a managed host.
ENTRYPOINT = "/home/test/.local/bin/rust-cleanup"
CONFIG_PATH = "/home/test/.config/rust-cleanup/config.toml"


class _AnsibleUndefined(StrictUndefined):
    """Undefined value that survives attribute access, as Ansible's does."""

    def __getattr__(self, name: str) -> _AnsibleUndefined:
        """Return this same undefined value for any attribute read.

        Parameters
        ----------
        name : str
            Attribute Jinja or Ansible asked for.

        Returns
        -------
        _AnsibleUndefined
            This same value, so a chained read stays undefined.

        Raises
        ------
        AttributeError
            If ``name`` is the marker Ansible uses to test for undefined
            values. Raising there is what lets Ansible's own guards see a
            genuinely undefined value rather than a truthy stand-in.
        """
        if name == "__UNSAFE__":
            raise AttributeError(name)
        return self


# Ansible renders these units without escaping, so matching that keeps the
# rendered contract equal to what a converged host writes; systemd unit text is
# not HTML output.
_ENVIRONMENT = Environment(
    # Templates import the shared unit-argument macro from their directory.
    loader=FileSystemLoader(ROLE / "templates"),
    autoescape=False,  # ruff: ignore[jinja2-autoescape-false] - unit text
    undefined=_AnsibleUndefined,
)
# Ansible registers a ``bool`` filter that Jinja does not ship, and the service
# template relies on it to read the opt-in switch as a truth value.
_ENVIRONMENT.filters["bool"] = bool
_CORE_FILTERS = FilterModule().filters()
# The install tasks decide with Ansible's own regex plugins; borrowing them keeps
# the evaluated verdict equal to the one a managed host reaches.
_ENVIRONMENT.filters["regex_escape"] = regex_escape
_ENVIRONMENT.filters["basename"] = _CORE_FILTERS["basename"]
_ENVIRONMENT.filters["dirname"] = _CORE_FILTERS["dirname"]
# The shim template quotes host paths for the shell with Ansible's ``quote``
# filter, which is ``shlex.quote``.
_ENVIRONMENT.filters["quote"] = shlex.quote
_ENVIRONMENT.tests["search"] = search
_ENVIRONMENT.tests["match"] = match


def render_template(name: str, **variables: object) -> str:
    """Render one raw role Jinja template with the supplied variables.

    Autoescaping is disabled because ``ansible.builtin.template`` renders these
    units without it: escaping a value here would make the rendered contract
    disagree with what a converged host actually writes. Undefined variables
    raise rather than rendering empty, so a variable the caller forgets to
    supply fails the test.

    Returns
    -------
    str
        The rendered unit file text.
    """
    source = (ROLE / "templates" / name).read_text(encoding="utf-8")
    return _ENVIRONMENT.from_string(source).render(**variables)


def evaluate(expression: object, variables: dict[str, object]) -> object:
    """Evaluate one task expression against the supplied variables.

    A bare ``when``-style condition is wrapped in a template so it renders to
    its truth value; a ``{{ }}`` expression renders as written.

    Returns
    -------
    object
        ``True`` or ``False`` for a boolean verdict, otherwise the rendered
        text.
    """
    text = str(expression)
    if "{{" not in text:
        text = "{{ " + text + " }}"
    rendered = _ENVIRONMENT.from_string(text).render(variables).strip()
    return {"True": True, "False": False}.get(rendered, rendered)


def service(*, manage_roots: bool) -> str:
    """Render the service unit with the opt-in switch set as requested.

    Returns
    -------
    str
        The rendered service unit text.
    """
    return render_template(
        "rust-cleanup.service.j2",
        rust_cleanup_entrypoint=ENTRYPOINT,
        rust_cleanup_config_path=CONFIG_PATH,
        rust_cleanup_manage_scan_roots=manage_roots,
        rust_cleanup_lease_cargo=False,
    )


def _render_default(value: object, variables: dict[str, object]) -> object:
    """Render one role default expression with the supplied variables.

    Returns
    -------
    object
        The rendered text, or the literal default unchanged when it is not a
        template string.
    """
    if not isinstance(value, str):
        return value
    return _ENVIRONMENT.from_string(value).render(variables)


def resolved_defaults(
    defaults: dict[str, object],
    *,
    home: str = "/home/test",
    xdg_config_home: str | None = None,
    gathered: bool = True,
) -> dict[str, object]:
    """Resolve the role defaults for a host with the requested environment.

    Defaults reference each other, so they are resolved in declaration order
    with the values already resolved available to the next expression.

    Parameters
    ----------
    defaults : dict[str, object]
        The role's raw default expressions.
    home : str, default="/home/test"
        Home directory the defaults render against.
    xdg_config_home : str | None, default=None
        ``XDG_CONFIG_HOME`` the host exports, or ``None`` for an unset value.
    gathered : bool, default=True
        Whether ``ansible_env`` is defined, as it is only after fact gathering.

    Returns
    -------
    dict[str, object]
        The defaults as a converged host resolves them.
    """
    environment: dict[str, object] = {}
    if gathered:
        host: dict[str, object] = {"HOME": home}
        if xdg_config_home is not None:
            host["XDG_CONFIG_HOME"] = xdg_config_home
        environment["ansible_env"] = host
    resolved: dict[str, object] = {}
    for name, value in defaults.items():
        resolved[name] = _render_default(
            value, {**environment, "rust_cleanup_home": home, **resolved}
        )
    return resolved


def run_toml_file(arguments: dict[str, object]) -> dict[str, object]:
    """Run the collection ``toml_file`` module in process.

    Returns
    -------
    dict[str, object]
        The module's exit payload.
    """
    module_test_utils.set_module_args(arguments)
    with pytest.raises(module_test_utils.AnsibleExitJsonError) as exc:
        toml_file.main()
    return typ.cast("dict[str, object]", exc.value.args[0])
