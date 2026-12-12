"""Resolve Bun global installation paths for Ansible modules.

This module exposes shared helpers used by the agent_configs and packaging Bun
modules. Call ``expand_home`` for shell-style home expansion, then use
``resolve_global_dir`` or ``resolve_global_bin_dir`` to derive the effective
Bun global package and binary directories from an explicit module parameter,
the relevant environment variable, or the repository default.

Example
-------
``resolve_global_dir("~/tools/bun-global")`` returns the expanded absolute
home-relative path for the caller's configured global package directory.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path


def expand_home(path: str) -> str:
    """Expand a tilde-prefixed path to the current user's home directory.

    Parameters
    ----------
    path : str
        Path that may begin with ``~`` or ``~user``.

    Returns
    -------
    str
        The expanded path. If ``pathlib.Path.expanduser`` cannot resolve the
        user portion of the path, the original path is returned unchanged.

    Examples
    --------
    >>> expand_home("/opt/bin") == str(Path("/opt/bin"))
    True
    >>> expand_home("~/bin") == str(Path.home() / "bin")
    True

    Both comparisons are built with ``Path`` rather than written as literals,
    because the caller's home directory is not fixed and neither is the
    separator. The second says the expansion happened; an example that also
    accepted the unchanged path would be satisfied by a function that expanded
    nothing, so the fallback is exercised in
    ``test_bun_packaging.py`` instead.
    """
    try:
        return str(Path(path).expanduser())
    except RuntimeError:
        return path


@dataclasses.dataclass(frozen=True, slots=True)
class BunDirectory:
    """One Bun directory and the two names that locate it.

    An explicit module parameter, then the directory's own environment
    variable, then the repository default. That precedence is one rule, but
    it was written out once per directory, so the two copies could only be
    told apart by reading their environment-variable name and their default
    string. Declaring them together keeps those two -- both plain strings --
    from being transposed.

    Attributes
    ----------
    env_var : str
        Environment variable supplying the directory when no parameter does.
    default : str
        Tilde-prefixed path used when neither the parameter nor the
        environment variable is set.
    """

    env_var: str
    default: str


def resolve_directory(directory: BunDirectory, param_value: str | None) -> str:
    """Resolve one Bun directory from an explicit parameter or the fallback.

    Parameters
    ----------
    directory : BunDirectory
        The directory's environment variable and default.
    param_value : str or None
        Explicit Ansible module parameter. When provided, this value takes
        precedence over the environment variable and the default.

    Returns
    -------
    str
        The resolved path after expanding ``~`` where possible.
    """
    if param_value:
        return expand_home(param_value)
    env_value = os.environ.get(directory.env_var)
    if env_value:
        return expand_home(env_value)
    return expand_home(directory.default)


# ``BunDirectory`` and ``resolve_directory`` are what ``resolve_global_dir``
# and ``resolve_global_bin_dir`` now call; those two names stay because
# modules import them by name.
GLOBAL_DIRECTORY = BunDirectory(
    env_var="BUN_INSTALL_GLOBAL_DIR", default="~/.bun/install/global"
)
GLOBAL_BIN_DIRECTORY = BunDirectory(env_var="BUN_INSTALL_BIN", default="~/.bun/bin")


def resolve_global_dir(param_value: str | None) -> str:
    """Resolve the Bun global package directory.

    Parameters
    ----------
    param_value : str or None
        Explicit Ansible module parameter. When provided, this value takes
        precedence over environment variables and defaults.

    Returns
    -------
    str
        The resolved path after expanding ``~`` where possible.

    Notes
    -----
    Precedence is ``param_value``, then ``BUN_INSTALL_GLOBAL_DIR``, then the
    default ``~/.bun/install/global`` path.
    """
    return resolve_directory(GLOBAL_DIRECTORY, param_value)


def resolve_global_bin_dir(param_value: str | None) -> str:
    """Resolve the Bun global binary directory.

    Parameters
    ----------
    param_value : str or None
        Explicit Ansible module parameter. When provided, this value takes
        precedence over environment variables and defaults.

    Returns
    -------
    str
        The resolved path after expanding ``~`` where possible.

    Notes
    -----
    Precedence is ``param_value``, then ``BUN_INSTALL_BIN``, then the default
    ``~/.bun/bin`` path.
    """
    return resolve_directory(GLOBAL_BIN_DIRECTORY, param_value)
