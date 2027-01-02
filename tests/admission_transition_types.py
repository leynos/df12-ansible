"""Small shared types for the admission transition harness and its cases.

These live apart from the harness so the case definitions can name a mutation
without importing the runner, and so the harness stays below the module-size
ceiling.
"""

from __future__ import annotations

import dataclasses
import typing as typ

from role_harness.runner_streams import StreamSource

if typ.TYPE_CHECKING:
    import collections.abc as cabc

TASK_INSTALL: typ.Final = "Install the pinned buildlimits package"
TASK_RESTART: typ.Final = "Restart the supervisor gracefully"
TASK_VERIFY_HEALTHY: typ.Final = "Require a healthy supervisor status"


@dataclasses.dataclass(frozen=True, slots=True)
class BoundaryProbes:
    """Boundary observations the production run must produce.

    Parameters
    ----------
    marker_at_install
        Intent presence at each package install invocation, in order.
    marker_at_config_write
        Intent presence when the configuration was replaced, if it was.
    marker_at_restart
        Intent presence at each restart invocation, in order.
    legacy_at_restart
        Both legacy paths' presence at each restart invocation, in order.
    """

    marker_at_install: tuple[bool, ...] = ()
    marker_at_config_write: bool | None = None
    marker_at_restart: tuple[bool, ...] = ()
    legacy_at_restart: tuple[tuple[bool, bool], ...] = ()


@dataclasses.dataclass(frozen=True, slots=True)
class Mutation:
    """One anchored change to copied production files.

    Parameters
    ----------
    files
        Production files relative to the admission role, such as
        ``tasks/install.yml``, that the transform reads.
    transform
        Function that receives the file text and returns the changed text.
    """

    files: tuple[str, ...]
    transform: cabc.Callable[[str], str]


class RunnerLike(StreamSource, typ.Protocol):
    """Subset of the Ansible Runner result the harness consumes."""

    rc: int
    status: str
    stats: object
    events: cabc.Iterable[object]


def require(*, condition: bool, message: str) -> None:
    """Fail a negative control whose intended evidence did not run.

    Parameters
    ----------
    condition
        Evidence that must hold.
    message
        Explanation when it does not.

    Raises
    ------
    AssertionError
        If the evidence does not hold.
    """
    if not condition:
        raise AssertionError(message)
