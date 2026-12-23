"""Unleased fallbacks of the Cargo shim and the journal that counts them.

When the lease cannot be taken the shim must say so on standard error, append
one line to the unleased-cargo journal and still run Cargo: a refused command
shape (journalled by the launcher itself, in the shim's journal), a launcher
that fails or is missing, a missing proxy, and the explicit bypass. The journal
stays one line per run and bounded.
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


def test_the_launcher_is_handed_the_shims_journal(host: ShimHost) -> None:
    """A refusal is the launcher's to record, so it is told where.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    """
    result = host.run(
        "build",
        environment={"FAKE_REFUSAL": "Cargo alias 'x' can redirect output"},
    )

    assert result.returncode == 0, result.stderr
    assert host.calls() == host.leased_calls("build"), "wrong hand-over"
    assert journal_kinds(host) == ["refused"], "the refusal was not counted once"


@pytest.mark.parametrize(
    ("environment", "detail"),
    [
        (
            {"FAKE_HELP_STATUS": "126", "FAKE_HELP_OUTPUT": "bad interpreter"},
            "status 126: bad interpreter",
        ),
        ({"FAKE_OLD_LAUNCHER": "1"}, "no --unleased-on-refusal"),
    ],
    ids=["broken", "older"],
)
def test_an_unusable_launcher_runs_cargo_unleased(
    host: ShimHost, environment: dict[str, str], detail: str
) -> None:
    """A launcher that cannot do its job is announced and journalled.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    environment : dict[str, str]
        Switches that make the stand-in launcher unusable.
    detail : str
        Text the warning and the journal must carry.
    """
    result = host.run("build", environment=environment)

    assert result.returncode == 0, result.stderr
    assert "running without a build-tree lease (launcher-failed)" in result.stderr, (
        "the unleased run was not announced"
    )
    assert detail in result.stderr, result.stderr
    assert host.calls() == [
        format_call("launcher", "--help"),
        _proxy_line("build"),
    ], "Cargo must run behind the failed check"
    assert journal_kinds(host) == ["launcher-failed"], "the run was not counted"
    assert detail in host.journal.read_text(encoding="utf-8"), "no reason kept"


def test_missing_launcher_runs_cargo_unleased(tmp_path: Path) -> None:
    """A missing launcher is a loud, journalled, unleased run.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory supplied by pytest.
    """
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
    """Without the proxy link, rustup names the toolchain's own Cargo.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory supplied by pytest.
    """
    host = build_host(tmp_path, with_proxy=False, with_rustup=True)

    result = host.run("+nightly", "build")

    assert result.returncode == 0, "the contract does not hold: result.returncode == 0"
    assert "proxy-missing" in result.stderr, (
        "the contract does not hold: 'proxy-missing' in result.stderr"
    )
    assert journal_kinds(host) == ["proxy-missing"], (
        "the contract does not hold: journal_kinds(host) == ['proxy-missing']"
    )
    expected = [
        format_call("rustup", "which", "cargo", suffix=" toolchain=nightly"),
        format_call("toolchain-cargo", "build", suffix=" toolchain=nightly"),
    ]
    assert host.calls() == expected, (
        "the fallback must ask rustup for the toolchain's Cargo and run it"
    )


def test_missing_proxy_and_rustup_stops_with_a_clear_status(
    tmp_path: Path,
) -> None:
    """With nothing to run, the shim fails loudly with the not-found status.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory supplied by pytest.
    """
    host = build_host(tmp_path, with_proxy=False)

    result = host.run("build")

    assert result.returncode == 127, (
        "the contract does not hold: result.returncode == 127"
    )
    assert "no Cargo could be found" in result.stderr, (
        "the contract does not hold: 'no Cargo could be found' in result.stderr"
    )


def test_explicit_bypass_is_journalled(host: ShimHost) -> None:
    """DF12_CARGO_LEASE_BYPASS=1 skips the launcher and leaves a record.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    """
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
    """Only the documented value bypasses leasing.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    """
    host.run("build", environment={"DF12_CARGO_LEASE_BYPASS": "0"})

    assert host.calls() == host.leased_calls("build"), "the lease was skipped"


def test_journal_holds_one_line_per_unleased_run(host: ShimHost) -> None:
    """Each unleased run appends exactly one line, so lines count the runs.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    """
    for _ in range(3):
        host.run("build", environment={"FAKE_HELP_STATUS": "1"})

    assert journal_kinds(host) == ["launcher-failed"] * 3, (
        "the contract does not hold: journal_kinds(host) == ['launcher-failed'] * 3"
    )
    assert "build" not in host.journal.read_text(encoding="utf-8"), (
        "the contract does not hold: 'build' not in host.journal.read_text(encoding='utf-8')"
    )


@pytest.mark.parametrize("fault", [{"FAKE_HELP_STATUS": "1"}, {}])
def test_journal_is_bounded(host: ShimHost, fault: dict[str, str]) -> None:
    """A journal past its limit is rotated, whoever is about to write it.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    fault : dict[str, str]
        Empty for a leased hand-over, where the launcher would do the writing.
    """
    host.journal.parent.mkdir(parents=True)
    host.journal.write_text("x" * 70_000, encoding="utf-8")

    host.run("build", environment=fault or {"FAKE_REFUSAL": "no manifest"})

    expected = ["launcher-failed"] if fault else ["refused"]
    assert journal_kinds(host) == expected, "the old lines were not moved aside"
    rotated = host.journal.with_name(host.journal.name + ".1")
    assert rotated.stat().st_size == 70_000, (
        "the contract does not hold: rotated.stat().st_size == 70000"
    )


def test_state_home_is_honoured_only_when_absolute(
    host: ShimHost, tmp_path: Path
) -> None:
    """The journal follows XDG_STATE_HOME as the cleaner's registry does.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    tmp_path : pathlib.Path
        Per-test directory supplied by pytest.
    """
    state = tmp_path / "state"
    host.run(
        "build",
        environment={"FAKE_HELP_STATUS": "1", "XDG_STATE_HOME": str(state)},
    )
    host.run(
        "build", environment={"FAKE_HELP_STATUS": "1", "XDG_STATE_HOME": "relative"}
    )

    assert (state / "rust-cleanup/unleased-cargo.log").exists(), (
        "the contract does not hold: (state / 'rust-cleanup/unleased-cargo.log').exists()"
    )
    assert journal_kinds(host) == ["launcher-failed"], (
        "the contract does not hold: journal_kinds(host) == ['launcher-failed']"
    )


def test_a_journal_that_cannot_be_written_is_reported(
    host: ShimHost, tmp_path: Path
) -> None:
    """An unwritable journal does not stop Cargo, but the run says so.

    Parameters
    ----------
    host : ShimHost
        Fixture: the rendered shim with a stand-in launcher and proxy.
    tmp_path : pathlib.Path
        Per-test directory supplied by pytest.
    """
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x", encoding="utf-8")

    result = host.run(
        "build",
        environment={"FAKE_HELP_STATUS": "1", "XDG_STATE_HOME": str(blocker)},
    )

    assert result.returncode == 0, "Cargo must still run"
    assert host.calls()[-1] == _proxy_line("build"), "Cargo must still run"
    assert "could not record" in result.stderr, (
        "the unrecorded run must be announced on standard error"
    )
