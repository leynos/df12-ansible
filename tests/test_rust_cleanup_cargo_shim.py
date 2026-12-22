"""Behaviour of the Cargo shim that runs builds under rust-cleanup-lease.

The shim replaces rustup's ``cargo`` proxy, so these tests state what a managed
build must see: a building command is leased before Cargo starts, a command
that cannot write a build tree stays off the launcher, and a lease that cannot
be taken is announced and journalled rather than silent.
"""

from __future__ import annotations

import typing as typ

import pytest
from rust_cleanup_cargo_shim_support import (
    ShimHost,
    build_host,
    format_call,
    journal_kinds,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def host(tmp_path: Path) -> ShimHost:
    """Return a host with a launcher and a proxy.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory supplied by pytest.

    Returns
    -------
    ShimHost
        The rendered shim with a stand-in launcher and proxy.
    """
    return build_host(tmp_path)


def _proxy_line(*arguments: str) -> str:
    """Return the log line the proxy writes for ``arguments``."""
    return format_call("proxy", *arguments)


def _resolves_units_first(host: ShimHost) -> bool:
    """Say whether the first stand-in call was the launcher resolving units."""
    first = host.calls()[0]
    return first.startswith("launcher argc=") and "[--print-units]" in first


@pytest.mark.parametrize(
    "arguments",
    [
        ("build",),
        ("test", "--workspace"),
        ("+nightly", "--color", "always", "clippy"),
        ("run", "--", "metadata"),
        ("nextest", "run"),
        ("install", "ripgrep"),
        ("install", "--path", ".", "--target-dir", "managed-target"),
        ("install", "--target-dir=managed-target", "--path", "."),
        ("binstall", "cargo-nextest"),
        ("+nightly", "binstall", "--no-confirm", "ripgrep"),
    ],
)
def test_building_command_is_leased_before_cargo_starts(
    host: ShimHost, arguments: tuple[str, ...]
) -> None:
    """The launcher resolves, then runs the proxy; Cargo never runs first.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    arguments : tuple[str, ...]
        Cargo arguments for this case.
    """
    result = host.run(*arguments)

    assert result.returncode == 0, result.stderr
    expected_calls = [
        format_call("launcher", "--print-units", "--", str(host.proxy), *arguments),
        format_call("launcher", "--", str(host.proxy), *arguments),
        _proxy_line(*arguments),
    ]
    assert host.calls() == expected_calls, (
        "the contract does not hold: host.calls() == expected_calls"
    )
    assert not journal_kinds(host), (
        "the contract does not hold: not journal_kinds(host)"
    )
    assert not result.stderr, "the contract does not hold: not result.stderr"


@pytest.mark.parametrize(
    "arguments",
    [
        (),
        ("--version",),
        ("-V",),
        ("metadata", "--format-version", "1"),
        ("+nightly", "metadata"),
        ("--color", "always", "locate-project"),
        ("install", "--list"),
        ("uninstall", "ripgrep"),
        ("binstall", "--help"),
        ("binstall", "-V"),
        ("binstall", "--dry-run", "ripgrep"),
        ("--manifest-path", "x/Cargo.toml", "tree"),
    ],
)
def test_command_that_writes_no_build_tree_skips_the_launcher(
    host: ShimHost, arguments: tuple[str, ...]
) -> None:
    """A command that cannot write a managed tree runs Cargo directly.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    arguments : tuple[str, ...]
        Cargo arguments for this case.
    """
    result = host.run(*arguments)

    assert result.returncode == 0, result.stderr
    assert host.calls() == [_proxy_line(*arguments)], (
        "the contract does not hold: host.calls() == [_proxy_line(*arguments)]"
    )
    assert not journal_kinds(host), (
        "the contract does not hold: not journal_kinds(host)"
    )


# Every word the shim sends straight to Cargo, listed here rather than read from
# the template, so that dropping one from the shim fails its case.
_NO_BUILD_WORDS = (
    "--version", "version", "help", "metadata", "locate-project", "config",
    "search", "new", "init", "uninstall", "login", "logout", "owner", "yank",
    "read-manifest", "pkgid", "verify-project", "add", "remove", "update",
    "fetch", "generate-lockfile", "tree", "vendor", "fmt",
)  # fmt: skip


@pytest.mark.parametrize("word", _NO_BUILD_WORDS)
def test_every_no_build_word_goes_straight_to_cargo(host: ShimHost, word: str) -> None:
    """Each word runs only the proxy, with its arguments intact and no journal.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    word : str
        Subcommand word that writes no build tree.
    """
    arguments = (word, "--flag", "two words")

    result = host.run(*arguments)

    assert result.returncode == 0, result.stderr
    assert host.calls() == [_proxy_line(*arguments)], "only the proxy may run"
    assert not journal_kinds(host), "a direct command is never journalled"


def test_option_value_is_not_mistaken_for_the_subcommand(host: ShimHost) -> None:
    """The value of a global option is skipped when finding the subcommand.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    """
    host.run("--target-dir", "metadata", "build")

    assert _resolves_units_first(host), (
        "the first call is not the launcher resolving units"
    )


def test_arguments_with_spaces_reach_the_proxy_intact(host: ShimHost) -> None:
    """Quoting survives both the resolution call and the real launch.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    """
    host.run("test", "a b", "--", "c  d")

    assert host.calls()[-1] == _proxy_line("test", "a b", "--", "c  d"), (
        "arguments must reach the proxy as separate, unsplit words"
    )


def test_cargo_status_passes_through(host: ShimHost) -> None:
    """The build's own exit status is the shim's, including status 2.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    """
    result = host.run("run", environment={"FAKE_PROXY_STATUS": "2"})

    assert result.returncode == 2, "the contract does not hold: result.returncode == 2"
    assert not journal_kinds(host), (
        "the contract does not hold: not journal_kinds(host)"
    )


def test_status_two_after_launch_is_not_treated_as_a_refusal(
    host: ShimHost,
) -> None:
    """Only the resolution call tells a refusal from a build result.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    """
    result = host.run("build", environment={"FAKE_RUN_STATUS": "2"})

    assert result.returncode == 2, "the contract does not hold: result.returncode == 2"
    assert not journal_kinds(host), (
        "the contract does not hold: not journal_kinds(host)"
    )
    assert len([line for line in host.calls() if line.startswith("proxy")]) == 0, (
        "the contract does not hold: len([line for line in host.calls() if line.startswith('proxy')]) == 0"
    )


def test_a_unicode_line_separator_in_an_argument_is_not_a_log_line_break(
    host: ShimHost,
) -> None:
    """Only a newline ends a stand-in's log line, so such words stay whole.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    """
    arguments = ("test", "a\u2028b\u2029c")

    host.run(*arguments)

    assert host.calls()[-1] == _proxy_line(*arguments), (
        "a line separator inside a word must not split the log line"
    )


def test_a_reason_cannot_override_the_recorded_kind(host: ShimHost) -> None:
    """The journal's own ``kind`` field wins over one spelt in the reason.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    """
    result = host.run("build", environment={"FAKE_REFUSAL": "kind=bypass"})

    assert result.returncode == 0, result.stderr
    assert journal_kinds(host) == ["refused"], "the reason overrode the kind"
