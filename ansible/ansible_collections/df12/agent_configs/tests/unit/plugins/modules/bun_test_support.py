"""Provide Bun-specific test cases for package path resolution contracts."""

from __future__ import annotations

import dataclasses as dc
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = ["BunPathResolverCase"]


@dc.dataclass(frozen=True, slots=True)
class BunPathResolverCase:
    """Inputs and expected suffix for a Bun path resolver contract.

    Attributes
    ----------
    resolver
        Resolver function receiving an optional explicit path.
    env_var_name
        Environment variable consulted when no explicit path is supplied.
    env_value
        Value assigned to the environment variable for the case.
    explicit_param
        Optional path that should take precedence over the environment value.
    expected_suffix
        Path suffix expected after resolving the case.
    """

    resolver: cabc.Callable[[str | None], str]
    env_var_name: str
    env_value: str
    explicit_param: str | None
    expected_suffix: str
