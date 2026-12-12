"""Run one Git attribute query under a bounded environment and timing span.

``git_attributes`` validates and coalesces requests and
``git_attribute_protocol`` builds and parses the exchange; this module owns the
process itself. It hands the process boundary a copied environment with only
the variables that would redirect ``git -C`` removed, runs a fixed argument
vector without a shell, reports one bounded start and finish span per process,
and turns a launch failure into ``GitProcessError`` so the Ansible boundary can
translate it once.

Only ``git_attribute_info`` and its tests use these helpers.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses as dc
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed argv, no shell.
import sys
import time
import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    git_attributes,
)

from .git_attributes import ERROR_PREFIX

# These select a different repository despite ``git -C``. Settings that only
# change how the *named* repository resolves its attributes stay in place, so
# the query answers as Git would answer for the caller.
GIT_REPOSITORY_REDIRECTS: tuple[str, ...] = (
    "GIT_COMMON_DIR",
    "GIT_DIR",
    "GIT_WORK_TREE",
)
_SPAN = "trace=ansible span=git-attribute-info"
_STDERR_EXCERPT_LIMIT = 300
# Git's exit status for a path outside any work tree.
_NOT_A_WORK_TREE_RC = 128


class GitProcessError(git_attributes.GitAttributeError):
    """Report a process that could not launch or answered unusably."""


def query_environment() -> dict[str, str]:
    """Return the caller's environment without the repository redirects.

    Returns
    -------
    dict[str, str]
        A copy of the current environment, so the query never mutates the
        process-global environment, with only the variables that would make
        ``git -C`` answer for another repository removed. Every other Git
        setting, including ``GIT_INDEX_FILE`` and ``GIT_ATTR_SOURCE``, is kept.
    """
    return {
        name: value
        for name, value in os.environ.items()
        if name not in GIT_REPOSITORY_REDIRECTS
    }


def _emit_span(stream: typ.TextIO | None, event: str) -> None:
    """Write one span event to *stream*, defaulting to the current stderr."""
    print(f"{_SPAN} {event}", file=sys.stderr if stream is None else stream)


# A process boundary callable: ``subprocess.run`` or a narrow fake in tests.
type ProcessExecutor = cabc.Callable[..., subprocess.CompletedProcess[bytes]]


@dc.dataclass(frozen=True, slots=True)
class GitRunner:
    """Run one Git argument vector with a copied environment and a span.

    Attributes
    ----------
    executor : ProcessExecutor
        Process boundary; defaults to ``subprocess.run`` and is replaced in
        tests with a fake rather than by patching the shared module.
    environment : Mapping[str, str] | None
        Environment override. ``None`` copies the current environment without
        the repository redirects for each call.
    clock : collections.abc.Callable[[], float]
        Monotonic clock used for the span's duration.
    stream : typing.TextIO | None
        Span sink. ``None`` writes to the current ``sys.stderr``, so a caller
        that replaces standard error still captures the events.
    """

    executor: ProcessExecutor = subprocess.run
    environment: cabc.Mapping[str, str] | None = None
    clock: cabc.Callable[[], float] = time.monotonic
    stream: typ.TextIO | None = None

    def __call__(
        self,
        argv: cabc.Sequence[str],
        *,
        repository: str,
        data: bytes | None = None,
    ) -> tuple[int, bytes, bytes]:
        """Run *argv* and return its status and raw output.

        Parameters
        ----------
        argv : collections.abc.Sequence[str]
            Fixed argument vector, run without a shell.
        repository : str
            Repository named by the caller, used only in a failure message.
        data : bytes | None
            Standard input; an empty payload when ``None``.

        Returns
        -------
        tuple[int, bytes, bytes]
            Exit status and raw standard output and error.

        Raises
        ------
        GitProcessError
            If the executable cannot start.
        """
        operation = "check-attr" if "check-attr" in argv else "rev-parse"
        environment = (
            query_environment() if self.environment is None else dict(self.environment)
        )
        started = self.clock()
        _emit_span(self.stream, f"operation={operation} lifecycle=start")
        outcome = "launch-failed"
        try:
            completed = self.executor(
                list(argv),
                input=b"" if data is None else data,
                capture_output=True,
                check=False,
                env=environment,
            )
        except OSError as exc:
            msg = (
                f"{ERROR_PREFIX} git-launch-failed: could not run {argv[0]!r} "
                f"for repository {repository!r}: {exc}"
            )
            raise GitProcessError(msg) from exc
        else:
            outcome = "ok" if completed.returncode == 0 else "failed"
            return completed.returncode, completed.stdout, completed.stderr
        finally:
            elapsed = round((self.clock() - started) * 1000)
            _emit_span(
                self.stream,
                f"operation={operation} lifecycle=finish outcome={outcome} "
                f"duration_ms={elapsed}",
            )


def _stderr_excerpt(stderr: object) -> str:
    """Return a bounded, replacement-decoded diagnostic excerpt.

    Returns
    -------
    str
        Stripped excerpt, ellipsis-truncated, or empty when unusable.
    """
    match stderr:
        case bytes():
            text = stderr.decode("utf-8", "replace")
        case str():
            text = stderr
        case _:
            return ""
    excerpt = text.strip()
    if len(excerpt) > _STDERR_EXCERPT_LIMIT:
        excerpt = excerpt[: _STDERR_EXCERPT_LIMIT - 3] + "..."
    return excerpt


def describe_failure(
    group: git_attributes.AttributeGroup, returncode: int, stderr: object
) -> str:
    """Describe a failed Git query with enough context to act on it.

    Parameters
    ----------
    group : git_attributes.AttributeGroup
        Group whose process failed.
    returncode : int
        Process exit status.
    stderr : object
        Raw standard error from the process boundary.

    Returns
    -------
    str
        Message naming the request identities, repository, attributes, exit
        status and a bounded stderr excerpt; 128 reads as an unreadable work
        tree rather than an attribute state.
    """
    queries = ", ".join(repr(query_id) for query_id in group.query_ids)
    attributes = ", ".join(repr(attribute) for attribute in group.attributes)
    if returncode == _NOT_A_WORK_TREE_RC:
        outcome = "is not a readable Git work tree"
    else:
        outcome = "could not be queried by git check-attr"
    message = (
        f"{ERROR_PREFIX} check-attr-failed: repository {group.repository!r} "
        f"{outcome} for queries {queries} with attributes {attributes} "
        f"(rc={returncode})"
    )
    excerpt = _stderr_excerpt(stderr)
    return f"{message}: {excerpt}" if excerpt else message
