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

import itertools
import tempfile
import typing as typ
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st
from rust_cleanup_cargo_shim_support import (
    ShimHost,
    build_host,
    format_call,
    journal_kinds,
    log_lines,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_PROPERTY_SETTINGS = settings(max_examples=40, deadline=None, database=None)

# The expected route is fixed by how each command line is built, not by parsing
# it: the generator knows which word is the subcommand because it put it there.
# The sets below are the oracle, written from Cargo's documented commands and
# kept apart from the shim's own case statement.
_BUILDING = (
    "build", "b", "test", "t", "run", "r", "check", "c", "clippy", "doc", "bench",
    "package", "publish", "install", "binstall", "nextest", "llvm-cov", "udeps",
)  # fmt: skip
_QUIET = (
    "metadata", "tree", "fmt", "locate-project", "new", "init", "uninstall",
    "add", "remove", "update", "fetch", "vendor", "search", "config", "help",
)  # fmt: skip
_NAMES = (*_BUILDING, *_QUIET, "x")


def _flatten(groups: list[list[str]]) -> list[str]:
    """Return the words of every group, in order."""
    return list(itertools.chain.from_iterable(groups))


_WORD = st.text(
    alphabet=st.characters(
        blacklist_categories=("Cs", "Cc"), blacklist_characters="\x00"
    ),
    max_size=12,
)
_TOOLCHAIN = st.sampled_from([[], ["+stable"], ["+nightly"]])
# Global options before the subcommand: flags, `--opt=value`, and options whose
# value is the next word, with values that spell subcommand names on purpose.
_GLOBAL = st.one_of(
    st.sampled_from([["-v"], ["-q"], ["--frozen"], ["--locked"], ["--offline"]]),
    st.sampled_from([["--color=never"], ["--config=a=b"], ["-Zunstable-options"]]),
    st.tuples(
        st.sampled_from([
            "--color",
            "--config",
            "-Z",
            "-C",
            "--manifest-path",
            "--target-dir",
        ]),
        st.sampled_from(_NAMES),
    ).map(list),
)
_GLOBALS = st.lists(_GLOBAL, max_size=3).map(_flatten)
_OPTION = st.sampled_from(
    [
        ["--list"], ["--dry-run"], ["--help"], ["-V"], ["--version"], ["--"],
        ["--target-dir=managed"], ["--target-dir", "managed"], ["--path", "."],
        ["--manifest-path", "x"], ["build"], ["metadata"],
        ["--", "--list"], ["--", "--dry-run"],
    ]
)  # fmt: skip
_TRAILING = st.lists(st.one_of(_OPTION, _WORD.map(lambda word: [word])), max_size=5)
_TRAILING_WORDS = _TRAILING.map(_flatten)
_REASON = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
    min_size=1,
    max_size=300,
)
_NO_BUILD_REQUESTS = {
    "install": {"--list"},
    "binstall": {"-h", "--help", "-V", "--version", "--dry-run"},
}


def _builds(subcommand: str, trailing: list[str]) -> bool:
    """Say whether a command line can write a build tree, by construction.

    Parameters
    ----------
    subcommand : str
        The subcommand the generator placed in the command line.
    trailing : list[str]
        The words the generator put after it.

    Returns
    -------
    bool
        False for commands that never build and for the listing, help,
        version and dry-run forms of ``install`` and ``binstall``.
    """
    if subcommand in _QUIET:
        return False
    before_terminator = (
        trailing[: trailing.index("--")] if "--" in trailing else trailing
    )
    return not set(before_terminator) & _NO_BUILD_REQUESTS.get(subcommand, set())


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


def _assert_route(words: list[str], subcommand: str, trailing: list[str]) -> None:
    """Run ``words`` through a fresh shim and assert the route it took.

    Parameters
    ----------
    words : list[str]
        The whole Cargo command line.
    subcommand : str
        The subcommand the generator placed in ``words``.
    trailing : list[str]
        The words the generator put after the subcommand.
    """
    proxy_call = format_call("proxy", *words)

    def check(host: ShimHost) -> None:
        """Assert the route and the words the proxy received."""
        result = host.run(*words)
        proxy = str(host.proxy)
        assert result.returncode == 0, result.stderr
        if _builds(subcommand, trailing):
            expected = [
                format_call("launcher", "--print-units", "--", proxy, *words),
                format_call("launcher", "--", proxy, *words),
                proxy_call,
            ]
        else:
            expected = [proxy_call]
        assert host.calls() == expected, f"wrong route for {words}"
        assert not journal_kinds(host), "a routed command is never journalled"

    _with_host(check)


@given(
    toolchain=_TOOLCHAIN,
    prefix=_GLOBALS,
    subcommand=st.sampled_from((*_BUILDING, *_QUIET)),
    trailing=_TRAILING_WORDS,
)
@settings(max_examples=100, deadline=None, database=None)
def test_the_launcher_is_reached_exactly_when_the_command_can_build(
    toolchain: list[str],
    prefix: list[str],
    subcommand: str,
    trailing: list[str],
) -> None:
    """Lease every command that can build, and no other, with words intact.

    Parameters
    ----------
    toolchain : list[str]
        Generated optional toolchain word.
    prefix : list[str]
        Generated global options, with and without values.
    subcommand : str
        Generated subcommand, building or not.
    trailing : list[str]
        Generated arguments after the subcommand.
    """
    _assert_route([*toolchain, *prefix, subcommand, *trailing], subcommand, trailing)


@given(
    toolchain=_TOOLCHAIN,
    option=st.sampled_from([
        "--color",
        "--config",
        "-Z",
        "-C",
        "--manifest-path",
        "--target-dir",
    ]),
    value=st.sampled_from(_QUIET),
    subcommand=st.sampled_from(_BUILDING),
)
@_PROPERTY_SETTINGS
def test_an_option_value_naming_a_quiet_command_cannot_hide_a_build(
    toolchain: list[str], option: str, value: str, subcommand: str
) -> None:
    """Skip the value of a global option when finding the subcommand.

    Parameters
    ----------
    toolchain : list[str]
        Generated optional toolchain word.
    option : str
        Generated global option that takes a value in the next word.
    value : str
        Generated value spelling a command that writes no build tree.
    subcommand : str
        Generated building subcommand that follows the option.
    """
    _assert_route([*toolchain, option, value, subcommand], subcommand, [])


@given(
    subcommand=st.sampled_from(sorted(_NO_BUILD_REQUESTS)),
    trailing=st.lists(_OPTION, max_size=4).map(_flatten),
)
@_PROPERTY_SETTINGS
def test_install_and_binstall_are_direct_only_for_their_no_build_requests(
    subcommand: str, trailing: list[str]
) -> None:
    """Lease install and binstall unless a request before ``--`` builds nothing.

    Parameters
    ----------
    subcommand : str
        Generated ``install`` or ``binstall``.
    trailing : list[str]
        Generated options, which may hold a request before or after ``--``.
    """
    _assert_route([subcommand, *trailing], subcommand, trailing)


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
@example(reasons=["kind=bypass", "a\u2028b\u2029c"], subcommand="build")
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
        lines = log_lines(host.journal)
        assert len(lines) == len(reasons), (reasons, lines)
        assert journal_kinds(host) == ["refused"] * len(reasons), lines
        assert all(len(line) < 400 for line in lines), "a detail is bounded"

    _with_host(check)
