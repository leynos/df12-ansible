"""Bounded telemetry for the managed launcher.

The launcher prints an operator diagnostic on every refusal and that text may
name a path or an operating system error. This module adds, beside it, one
restricted ``launcher_run`` record per launch carrying only the result, the
fixed refusal category and how long each phase took, plus one
``launcher_disconnect`` record when an attached session loses the engine.
Nothing here changes what the launcher decides, prints or returns: emission is
best-effort and silent on failure.

The launcher runs as the owner inside each agent session, so these records
are self-reported by a process in the agent's own context. The sampler
therefore counts them as claims about the launcher, not as proof about the
engine. See ``docs/adrs/adr-0027-codegraph-telemetry-path.md``.
"""

from __future__ import annotations

import contextlib
import importlib
import time
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from codegraph_telemetry.journal import Emitter

SOURCE = "launcher"
PHASES = ("workspace", "socket", "attach")
_CATEGORY_PREFIX = "[codegraph-mcp-"


def category_token(category: str) -> str:
    """Turn a bracketed diagnostic category into its schema token.

    Parameters
    ----------
    category : str
        A ``CATEGORY_*`` constant, such as ``[codegraph-mcp-engine-owner]``.

    Returns
    -------
    str
        The token, such as ``engine_owner``.
    """
    return category.removeprefix(_CATEGORY_PREFIX).removesuffix("]").replace("-", "_")


def system_emitter() -> Emitter | None:
    """Build the journal emitter, or ``None`` if the package is not installed.

    Returns
    -------
    Emitter | None
        An emitter on the journal socket, or ``None`` so that a partial
        install leaves the launcher exactly as it was.
    """
    try:
        journal = importlib.import_module("codegraph_telemetry.journal")
    except ImportError:
        return None
    return journal.Emitter()


class LaunchRecorder:
    """Time the launcher's phases and report how the launch ended."""

    def __init__(
        self,
        emitter: Emitter | None,
        clock: cabc.Callable[[], float] = time.monotonic,
    ) -> None:
        """Record through ``emitter`` (``None`` disables recording)."""
        self._emitter = emitter
        self._clock = clock
        self._durations: dict[str, float] = {}

    @contextlib.contextmanager
    def phase(self, name: str) -> cabc.Iterator[None]:
        """Time one phase, including a phase that ends in a refusal.

        Parameters
        ----------
        name : str
            One of :data:`PHASES`.

        Yields
        ------
        None
            Control to the phase body.
        """
        started = self._clock()
        try:
            yield
        finally:
            self._durations[name] = self._clock() - started

    def _launch_fields(self) -> dict[str, object]:
        """Return the duration fields of the phases that ran.

        Returns
        -------
        dict[str, object]
            ``<phase>_seconds`` for each recorded phase.
        """
        return {f"{name}_seconds": value for name, value in self._durations.items()}

    def attached(self) -> None:
        """Record that the launch reached the engine."""
        self._emit("launcher_run", launch_result="attached", **self._launch_fields())

    def refused(self, category: str) -> None:
        """Record that the launch was refused with ``category``."""
        self._emit(
            "launcher_run",
            launch_result="refused",
            launcher_category=category_token(category),
            **self._launch_fields(),
        )

    def disconnected(self) -> None:
        """Record that an attached session lost the engine."""
        self._emit("launcher_disconnect")

    def close(self) -> None:
        """Release the journal socket."""
        if self._emitter is not None:
            self._emitter.close()

    def _emit(self, event: str, **fields: object) -> None:
        """Send one record if recording is enabled."""
        if self._emitter is not None:
            self._emitter.emit(SOURCE, event, **fields)
