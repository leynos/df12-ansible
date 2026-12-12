"""Environment defaults shared by the CI helper scripts.

Both ``ci_image_store.py`` and ``ci_resource_sampler.py`` read their
command-line defaults and their step-summary destination from the environment,
and both must treat a variable set to the empty string as unset. GitHub Actions
leaves a variable defined but empty when a workflow writes it from an unset
context, so the difference matters: a blank path is not a path.

The rule is small but not obvious, and getting it wrong fails silently — a
default of ``''`` names no file and writes the report nowhere. It lives here
so the two scripts cannot drift apart on it.
"""

from __future__ import annotations

import os

__all__ = ["environment_default"]


def environment_default(name: str) -> str | None:
    """Read one environment variable, treating a blank value as unset.

    Parameters
    ----------
    name
        The variable to read.

    Returns
    -------
    str | None
        The stripped value, or ``None`` when the variable is unset or blank.
        Surrounding whitespace is removed, and a value that is entirely blank
        counts as unset: treating it as a value would name a path ``''`` and
        send output nowhere.

    Examples
    --------
    >>> import os
    >>> os.environ["CI_EXAMPLE_UNSET"] = "   "
    >>> environment_default("CI_EXAMPLE_UNSET") is None
    True
    >>> os.environ["CI_EXAMPLE_UNSET"] = " /tmp/report "
    >>> environment_default("CI_EXAMPLE_UNSET")
    '/tmp/report'
    """
    value = os.environ.get(name, "").strip()
    return value or None
