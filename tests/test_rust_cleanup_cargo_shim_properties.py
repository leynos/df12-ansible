"""Property tests for the Cargo lease shim over generated command lines.

Fixed tables cannot cover the space of Cargo command lines, so these tests
render the real shim and run it against the stand-in launcher and proxy for
generated ones. The invariants are the ones that keep the lease sound: a
building command is resolved and leased before Cargo starts, a command that
writes no build tree never touches the launcher, option values are never taken
for the subcommand, every argument reaches Cargo as its own word, Cargo's exit
status is the shim's, and each unleased run leaves exactly one journal line.
"""

from __future__ import annotations

import tempfile
import typing as typ
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st
from rust_cleanup_cargo_shim_support import (
    ShimHost,
    build_host,
    format_call,
    journal_kinds,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_PROPERTY_SETTINGS = settings(max_examples=40, deadline=None, database=None)
_BUILDING = ("build", "test", "run", "check", "clippy", "doc", "bench", "nextest")
_QUIET = ("metadata", "tree", "fmt", "locate-project", "new", "uninstall")
_VALUE_OPTIONS = ("--color", "-Z", "-C", "--manifest-path", "--target-dir")
_WORD = st.text(
    alphabet=st.characters(
        blacklist_categories=("Cs", "Cc"), blacklist_characters="\x00"
    ),
    max_size=12,
)
_TRAILING = st.lists(_WORD, max_size=5)
_TOOLCHAIN = st.sampled_from([[], ["+stable"], ["+nightly"]])
_PREFIX = st.lists(
    st.tuples(
        st.sampled_from(_VALUE_OPTIONS), st.sampled_from((*_QUIET, *_BUILDING, "x"))
    ),
    max_size=2,
)
_REASON = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
    min_size=1,
    max_size=300,
)


def _command(
    toolchain: list[str],
    prefix: list[tuple[str, str]],
    subcommand: str,
    trailing: list[str],
) -> list[str]:
    """Return a Cargo command line from its parts.

    Parameters
    ----------
    toolchain : list[str]
        Optional ``+toolchain`` word.
    prefix : list[tuple[str, str]]
        Global options each followed by their value, which may spell a
        subcommand name on purpose.
    subcommand : str
        The real subcommand.
    trailing : list[str]
        Arguments after the subcommand, kept as separate words.

    Returns
    -------
    list[str]
        The words Cargo would be given.
    """
    options = [word for pair in prefix for word in pair]
    return [*toolchain, *options, subcommand, *trailing]


def _with_host(body: cabc.Callable[[ShimHost], None], **host_options: bool) -> None:
    """Run ``body`` against a fresh host in a throwaway directory.

    Parameters
    ----------
    body : Callable[[ShimHost], None]
        The check to run.
    **host_options : bool
        Passed to ``build_host``.
    """
    with tempfile.TemporaryDirectory() as directory:
        body(build_host(Path(directory), **host_options))


@given(
    toolchain=_TOOLCHAIN,
    prefix=_PREFIX,
    subcommand=st.sampled_from(_BUILDING),
    trailing=_TRAILING,
)
@_PROPERTY_SETTINGS
def test_a_building_command_is_resolved_then_leased_with_its_words_intact(
    toolchain: list[str],
    prefix: list[tuple[str, str]],
    subcommand: str,
    trailing: list[str],
) -> None:
    """Resolve first, launch under the lease, and reach Cargo word for word.

    Parameters
    ----------
    toolchain : list[str]
        Generated optional toolchain word.
    prefix : list[tuple[str, str]]
        Generated global options with values, some spelling subcommand names.
    subcommand : str
        Generated building subcommand.
    trailing : list[str]
        Generated trailing arguments.
    """
    words = _command(toolchain, prefix, subcommand, trailing)

    def check(host: ShimHost) -> None:
        """Assert the call order and argument boundaries for ``words``."""
        result = host.run(*words)
        proxy = str(host.proxy)
        assert result.returncode == 0, result.stderr
        assert host.calls() == [
            format_call("launcher", "--print-units", "--", proxy, *words),
            format_call("launcher", "--", proxy, *words),
            format_call("proxy", *words),
        ], f"a leased command must resolve, launch, then run: {words}"
        assert not journal_kinds(host), "a leased command is never journalled"

    _with_host(check)


@given(
    toolchain=_TOOLCHAIN,
    prefix=_PREFIX,
    subcommand=st.sampled_from(_QUIET),
    trailing=_TRAILING,
)
@_PROPERTY_SETTINGS
def test_a_command_that_writes_no_build_tree_never_touches_the_launcher(
    toolchain: list[str],
    prefix: list[tuple[str, str]],
    subcommand: str,
    trailing: list[str],
) -> None:
    """Run Cargo directly, with every word intact, and leave no journal.

    Parameters
    ----------
    toolchain : list[str]
        Generated optional toolchain word.
    prefix : list[tuple[str, str]]
        Generated global options with values, some spelling building names.
    subcommand : str
        Generated subcommand that writes no managed tree.
    trailing : list[str]
        Generated trailing arguments.
    """
    words = _command(toolchain, prefix, subcommand, trailing)

    def check(host: ShimHost) -> None:
        """Assert only the proxy ran, with the words as given."""
        result = host.run(*words)
        assert result.returncode == 0, result.stderr
        assert host.calls() == [format_call("proxy", *words)], (
            f"the launcher must not be called for {words}"
        )
        assert not journal_kinds(host), "a direct command is never journalled"

    _with_host(check)


@given(
    status=st.integers(min_value=0, max_value=255),
    subcommand=st.sampled_from((*_BUILDING, *_QUIET)),
)
@_PROPERTY_SETTINGS
def test_cargos_exit_status_is_the_shims_exit_status(
    status: int, subcommand: str
) -> None:
    """Pass every exit status through, status 2 included, without a journal line.

    Parameters
    ----------
    status : int
        Generated exit status for the stand-in proxy.
    subcommand : str
        Generated subcommand, leased or direct.
    """

    def check(host: ShimHost) -> None:
        """Assert the status and the empty journal."""
        result = host.run(subcommand, environment={"FAKE_PROXY_STATUS": str(status)})
        assert result.returncode == status, (subcommand, status, result.returncode)
        assert not journal_kinds(host), "a build's own status is not a refusal"

    _with_host(check)


@given(
    reasons=st.lists(_REASON, min_size=1, max_size=4),
    subcommand=st.sampled_from(_BUILDING),
)
@_PROPERTY_SETTINGS
def test_each_unleased_run_leaves_exactly_one_journal_line(
    reasons: list[str], subcommand: str
) -> None:
    """Count one line per refused run, however the reason is spelt.

    Parameters
    ----------
    reasons : list[str]
        Generated refusal texts, which may hold newlines and control characters.
    subcommand : str
        Generated building subcommand.
    """

    def check(host: ShimHost) -> None:
        """Assert one single-line journal entry per run, without the command."""
        for reason in reasons:
            result = host.run(subcommand, environment={"FAKE_REFUSAL": reason})
            assert result.returncode == 0, result.stderr
        lines = host.journal.read_text(encoding="utf-8").splitlines()
        assert len(lines) == len(reasons), (reasons, lines)
        assert journal_kinds(host) == ["refused"] * len(reasons), lines
        assert all(len(line) < 400 for line in lines), "a detail is bounded"

    _with_host(check)
