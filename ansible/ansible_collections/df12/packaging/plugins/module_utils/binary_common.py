"""Resolve executable paths for installer modules.

For example, ``resolve_binary("bun")`` returns the path found on ``PATH``
or raises ``ValueError`` when the executable is unavailable.
"""

import shutil


def resolve_binary(value: str) -> str:
    """Resolve the path to a named installer executable.

    Parameters
    ----------
    value : str
        Executable path or command name.

    Returns
    -------
    str
        Resolved executable path.

    Raises
    ------
    ValueError
        If ``value`` does not name an executable found on ``PATH``.

    Notes
    -----
    Resolution uses ``shutil.which``, so an explicit path is returned as-is
    when it is executable and a bare command name is searched on ``PATH``.

    Examples
    --------
    A module's default is the bare command name, which is searched on
    ``PATH``::

        resolve_binary("bun")

    An explicit path is returned unchanged when it is executable::

        resolve_binary("/usr/local/bin/bun")

    Either call raises ``ValueError`` when nothing executable matches::

        resolve_binary("definitely-not-installed")
    """
    path = shutil.which(value)
    if path:
        return path
    msg = f"Could not find executable: {value}"
    raise ValueError(msg)
