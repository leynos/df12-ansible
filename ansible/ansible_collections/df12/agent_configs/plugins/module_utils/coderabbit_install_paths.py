"""Home-directory path expansion for the CodeRabbit CLI installer.

The role and module accept ``~``, ``~/...``, ``~user`` and ``~user/...``
shorthand for the managed home and install directories. This module resolves
those forms to absolute paths before any filesystem writes.

Public API
----------
expand_home_dir(path: str) -> Path
    Expand supported home-directory shorthand and return an absolute path.

Examples
--------
>>> expand_home_dir("~/bin").is_absolute()
True
"""

from __future__ import annotations

import pwd
from pathlib import Path


def _resolve_named_user_home(path: str) -> Path:
    """Resolve a ``~user`` or ``~user/suffix`` path via the password database."""  # ruff: ignore[docstring-missing-returns, docstring-missing-exception] - private helper contract.
    user_part, separator, suffix = path[1:].partition("/")
    if not user_part:
        return Path(path).expanduser().resolve()
    try:
        user_home = Path(pwd.getpwnam(user_part).pw_dir)
    except KeyError as exc:
        msg = f"Could not resolve home directory for user: {user_part}"
        raise ValueError(msg) from exc
    return (user_home / suffix.lstrip("/") if separator else user_home).resolve()


def expand_home_dir(path: str) -> Path:
    """Expand home-directory shorthand and return an absolute path.

    Parameters
    ----------
    path
        Path that may begin with ``~``, ``~/``, ``~user``, or ``~user/``.

    Returns
    -------
    Path
        Absolute path after expanding supported home-directory syntax.

    Raises
    ------
    ValueError
        Raised when a named home directory cannot be found.
    OSError
        Propagated when the expanded path cannot be resolved.

    """  # ruff: ignore[docstring-extraneous-exception] - public contract documents propagated filesystem errors.
    if not path:
        return Path("~/.local/bin").expanduser().resolve()
    if path == "~" or path.startswith("~/"):
        return Path(path).expanduser().resolve()
    if path.startswith("~"):
        return _resolve_named_user_home(path)
    return Path(path).resolve()
