"""Runner doubles shared by the role harness contract tests.

The doubles satisfy the private ``_RunnerLike`` protocol that
``runner_support._parse_role_result`` consumes, so parser contract tests in
different modules exercise the same runner-shaped inputs.
"""

from __future__ import annotations

import dataclasses
import io
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc


class QuietStreams:
    """Give a runner double the two streams of a run that wrote nothing."""

    __slots__ = ()

    @property
    def stdout(self) -> io.TextIOWrapper:
        """A new handle on an empty standard output.

        Returns
        -------
        io.TextIOWrapper
            The empty stream.
        """
        return io.TextIOWrapper(io.BytesIO(), encoding="utf-8")

    @property
    def stderr(self) -> io.TextIOWrapper:
        """A new handle on an empty standard error.

        Returns
        -------
        io.TextIOWrapper
            The empty stream.
        """
        return io.TextIOWrapper(io.BytesIO(), encoding="utf-8")


@dataclasses.dataclass(slots=True)
class DegenerateRunner(QuietStreams):
    """Runner double with completed process metadata but no usable stats.

    Parameters
    ----------
    rc
        Completed process return code the parser reads.
    status
        Completed process status the parser reads.
    stats
        Runner statistics presented to the parser; the default empty mapping
        stands in for a result whose statistics were not collected.
    events
        Iterable of runner events presented to the parser.
    """

    rc: int = 2
    status: str = "failed"
    stats: object = dataclasses.field(default_factory=dict)
    events: cabc.Iterable[object] = ()
