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
    journal_kinds,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

_LAUNCHER_PREFIX = "launcher "


@pytest.fixture
def host(tmp_path: Path) -> ShimHost:
    """Return a host with a launcher and a proxy."""
    return build_host(tmp_path)


def _proxy_line(*arguments: str) -> str:
    """Return the log line the proxy writes for ``arguments``."""
    return "proxy " + " ".join(arguments) if arguments else "proxy "


@pytest.mark.parametrize(
    "arguments",
    [
        ("build",),
        ("test", "--workspace"),
        ("+nightly", "--color", "always", "clippy"),
        ("run", "--", "metadata"),
        ("nextest", "run"),
    ],
)
def test_building_command_is_leased_before_cargo_starts(
    host: ShimHost, arguments: tuple[str, ...]
) -> None:
    """The launcher resolves, then runs the proxy; Cargo never runs first."""
    result = host.run(*arguments)

    assert result.returncode == 0, result.stderr
    expected_calls = [
        f"{_LAUNCHER_PREFIX}--print-units -- {host.proxy} {' '.join(arguments)}",
        f"{_LAUNCHER_PREFIX}-- {host.proxy} {' '.join(arguments)}",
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
        ("install", "ripgrep"),
        ("binstall", "cargo-nextest"),
        ("--manifest-path", "x/Cargo.toml", "tree"),
    ],
)
def test_command_that_writes_no_build_tree_skips_the_launcher(
    host: ShimHost, arguments: tuple[str, ...]
) -> None:
    """A command that cannot write a managed tree runs Cargo directly."""
    result = host.run(*arguments)

    assert result.returncode == 0, result.stderr
    assert host.calls() == [_proxy_line(*arguments)], (
        "the contract does not hold: host.calls() == [_proxy_line(*arguments)]"
    )
    assert not journal_kinds(host), (
        "the contract does not hold: not journal_kinds(host)"
    )


def test_option_value_is_not_mistaken_for_the_subcommand(host: ShimHost) -> None:
    """The value of a global option is skipped when finding the subcommand."""
    host.run("--target-dir", "metadata", "build")

    assert host.calls()[0].startswith(f"{_LAUNCHER_PREFIX}--print-units"), (
        "the first call is not the launcher resolving units"
    )


def test_arguments_with_spaces_reach_the_proxy_intact(host: ShimHost) -> None:
    """Quoting survives both the resolution call and the real launch."""
    host.run("test", "a b", "--", "c  d")

    assert host.calls()[-1] == "proxy test a b -- c  d", (
        "the contract does not hold: host.calls()[-1] == 'proxy test a b -- c d'"
    )


def test_cargo_status_passes_through(host: ShimHost) -> None:
    """The build's own exit status is the shim's, including status 2."""
    result = host.run("run", environment={"FAKE_PROXY_STATUS": "2"})

    assert result.returncode == 2, "the contract does not hold: result.returncode == 2"
    assert not journal_kinds(host), (
        "the contract does not hold: not journal_kinds(host)"
    )


def test_status_two_after_launch_is_not_treated_as_a_refusal(
    host: ShimHost,
) -> None:
    """Only the resolution call tells a refusal from a build result."""
    result = host.run("build", environment={"FAKE_RUN_STATUS": "2"})

    assert result.returncode == 2, "the contract does not hold: result.returncode == 2"
    assert not journal_kinds(host), (
        "the contract does not hold: not journal_kinds(host)"
    )
    assert len([line for line in host.calls() if line.startswith("proxy")]) == 0, (
        "the contract does not hold: len([line for line in host.calls() if line.startswith('proxy')]) == 0"
    )


def test_refusal_runs_cargo_unleased_and_says_so(host: ShimHost) -> None:
    """A refused command shape runs unleased, loudly and journalled."""
    result = host.run(
        "build",
        environment={"FAKE_REFUSAL": "Cargo alias 'x' can redirect output"},
    )

    assert result.returncode == 0, "the contract does not hold: result.returncode == 0"
    assert "running without a build-tree lease (refused)" in result.stderr, (
        "the contract does not hold: 'running without a build-tree lease (refused)' in result.stderr"
    )
    assert "Cargo alias 'x' can redirect output" in result.stderr, (
        "the contract does not hold: \"Cargo alias 'x' can redirect output\" in result.stderr"
    )
    assert host.calls()[-1] == _proxy_line("build"), (
        "the contract does not hold: host.calls()[-1] == _proxy_line('build')"
    )
    assert not any(
        line == f"{_LAUNCHER_PREFIX}-- {host.proxy} build" for line in host.calls()
    ), "the build was launched despite the refusal"
    assert journal_kinds(host) == ["refused"], (
        "the contract does not hold: journal_kinds(host) == ['refused']"
    )
    assert "Cargo alias 'x'" in host.journal.read_text(encoding="utf-8"), (
        "the contract does not hold: \"Cargo alias 'x'\" in host.journal.read_text(encoding='utf-8')"
    )


def test_launcher_failure_runs_cargo_unleased(host: ShimHost) -> None:
    """A launcher that fails for another reason is also announced and journalled."""
    result = host.run("build", environment={"FAKE_PRINT_STATUS": "126"})

    assert result.returncode == 0, "the contract does not hold: result.returncode == 0"
    assert "launcher-failed" in result.stderr, (
        "the contract does not hold: 'launcher-failed' in result.stderr"
    )
    assert journal_kinds(host) == ["launcher-failed"], (
        "the contract does not hold: journal_kinds(host) == ['launcher-failed']"
    )


def test_missing_launcher_runs_cargo_unleased(tmp_path: Path) -> None:
    """A missing launcher is a loud, journalled, unleased run."""
    host = build_host(tmp_path, with_launcher=False)

    result = host.run("build")

    assert result.returncode == 0, "the contract does not hold: result.returncode == 0"
    assert "launcher-missing" in result.stderr, (
        "the contract does not hold: 'launcher-missing' in result.stderr"
    )
    assert host.calls() == [_proxy_line("build")], (
        "the contract does not hold: host.calls() == [_proxy_line('build')]"
    )
    assert journal_kinds(host) == ["launcher-missing"], (
        "the contract does not hold: journal_kinds(host) == ['launcher-missing']"
    )


def test_missing_proxy_falls_back_to_the_toolchain_cargo(tmp_path: Path) -> None:
    """Without the proxy link, rustup names the toolchain's own Cargo."""
    host = build_host(tmp_path, with_proxy=False, with_rustup=True)

    result = host.run("+nightly", "build")

    assert result.returncode == 0, "the contract does not hold: result.returncode == 0"
    assert "proxy-missing" in result.stderr, (
        "the contract does not hold: 'proxy-missing' in result.stderr"
    )
    assert journal_kinds(host) == ["proxy-missing"], (
        "the contract does not hold: journal_kinds(host) == ['proxy-missing']"
    )
    assert host.calls() == [
        "rustup which cargo toolchain=nightly",
        "toolchain-cargo build toolchain=nightly",
    ], (
        "the contract does not hold: host.calls() == ['rustup which cargo toolchain=nightly', 'toolchain-ca"
    )


def test_missing_proxy_and_rustup_stops_with_a_clear_status(
    tmp_path: Path,
) -> None:
    """With nothing to run, the shim fails loudly with the not-found status."""
    host = build_host(tmp_path, with_proxy=False)

    result = host.run("build")

    assert result.returncode == 127, (
        "the contract does not hold: result.returncode == 127"
    )
    assert "no Cargo could be found" in result.stderr, (
        "the contract does not hold: 'no Cargo could be found' in result.stderr"
    )


def test_explicit_bypass_is_journalled(host: ShimHost) -> None:
    """DF12_CARGO_LEASE_BYPASS=1 skips the launcher and leaves a record."""
    result = host.run("build", environment={"DF12_CARGO_LEASE_BYPASS": "1"})

    assert result.returncode == 0, "the contract does not hold: result.returncode == 0"
    assert "bypass" in result.stderr, (
        "the contract does not hold: 'bypass' in result.stderr"
    )
    assert host.calls() == [_proxy_line("build")], (
        "the contract does not hold: host.calls() == [_proxy_line('build')]"
    )
    assert journal_kinds(host) == ["bypass"], (
        "the contract does not hold: journal_kinds(host) == ['bypass']"
    )


def test_bypass_value_other_than_one_does_not_bypass(host: ShimHost) -> None:
    """Only the documented value bypasses leasing."""
    host.run("build", environment={"DF12_CARGO_LEASE_BYPASS": "0"})

    assert host.calls()[0].startswith(f"{_LAUNCHER_PREFIX}--print-units"), (
        "the first call is not the launcher resolving units"
    )


def test_journal_holds_one_line_per_unleased_run(host: ShimHost) -> None:
    """Each unleased run appends exactly one line, so lines count the runs."""
    for _ in range(3):
        host.run("build", environment={"FAKE_REFUSAL": "no manifest"})

    assert journal_kinds(host) == ["refused"] * 3, (
        "the contract does not hold: journal_kinds(host) == ['refused'] * 3"
    )
    assert "build" not in host.journal.read_text(encoding="utf-8"), (
        "the contract does not hold: 'build' not in host.journal.read_text(encoding='utf-8')"
    )


def test_journal_is_bounded(host: ShimHost) -> None:
    """A journal past its limit is rotated once rather than growing."""
    host.journal.parent.mkdir(parents=True)
    host.journal.write_text("x" * 70_000, encoding="utf-8")

    host.run("build", environment={"FAKE_REFUSAL": "no manifest"})

    assert journal_kinds(host) == ["refused"], (
        "the contract does not hold: journal_kinds(host) == ['refused']"
    )
    rotated = host.journal.with_name(host.journal.name + ".1")
    assert rotated.stat().st_size == 70_000, (
        "the contract does not hold: rotated.stat().st_size == 70000"
    )


def test_state_home_is_honoured_only_when_absolute(
    host: ShimHost, tmp_path: Path
) -> None:
    """The journal follows XDG_STATE_HOME as the cleaner's registry does."""
    state = tmp_path / "state"
    host.run(
        "build",
        environment={"FAKE_REFUSAL": "x", "XDG_STATE_HOME": str(state)},
    )
    host.run("build", environment={"FAKE_REFUSAL": "x", "XDG_STATE_HOME": "relative"})

    assert (state / "rust-cleanup/unleased-cargo.log").exists(), (
        "the contract does not hold: (state / 'rust-cleanup/unleased-cargo.log').exists()"
    )
    assert journal_kinds(host) == ["refused"], (
        "the contract does not hold: journal_kinds(host) == ['refused']"
    )
