"""Test the helper functions of the fake-uv Molecule fixture.

fake-uv.py is a deterministic stand-in for the real ``uv`` CLI used by the
rocky10 uv_tools Molecule scenario. This module exercises its internal helpers
directly by importing the script via ``importlib.util.spec_from_file_location``.

Coverage:
- ``_write_installed_tools``: atomic rename from a ``.tmp`` sibling and
  owner-only (``0o600``) file permissions.
- ``_locked_state_update``: exclusive ``fcntl`` locking, ``0o600`` lock-file
  permissions, and serialisation of concurrent callbacks.
- ``tool list`` output: sorted ``{name} v{version}`` format.
- Property-based invariants (Hypothesis): round-trip fidelity, permission
  stability, merge correctness, and no-lost-writes under concurrent access.
"""

from __future__ import annotations

import stat
import threading
import typing as typ
from pathlib import Path

from fake_uv_helpers import (
    HANG_TIMEOUT_SECS,
    FakeUvModule,
    _tool_name_st,
    _tool_text,
    isolated,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    import pytest


def test_write_installed_tools_creates_file_with_restricted_permissions(
    fake_uv,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Write installed tools to a JSON file with owner-only (0o600) permissions."""
    state_path = tmp_path / "state.json"
    monkeypatch.setattr(fake_uv, "STATE_PATH", state_path)

    fake_uv._write_installed_tools({"ruff": "1.0.0"})

    assert state_path.exists()
    assert fake_uv.json.loads(state_path.read_text(encoding="utf-8")) == {
        "ruff": "1.0.0"
    }
    assert oct(stat.S_IMODE(state_path.stat().st_mode)) == "0o600"


def test_write_installed_tools_is_atomic(
    fake_uv,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Confirm that _write_installed_tools renames a .tmp sibling atomically."""
    state_path = tmp_path / "state.json"
    recorded_calls = []

    def fake_replace(source, target) -> None:
        """Record the atomic rename request."""
        recorded_calls.append((source, target))

    monkeypatch.setattr(fake_uv, "STATE_PATH", state_path)
    monkeypatch.setattr(fake_uv.os, "replace", fake_replace)

    fake_uv._write_installed_tools({})

    assert recorded_calls == [(state_path.with_suffix(".tmp"), state_path)]


def test_locked_state_update_mutates_state(
    fake_uv,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Confirm that _locked_state_update persists the callback's mutation."""
    monkeypatch.setattr(fake_uv, "STATE_PATH", tmp_path / "state.json")

    fake_uv._locked_state_update(
        lambda state: state.update({"ansible": "2.17.0"}) or True
    )

    assert fake_uv._read_installed_tools() == {"ansible": "2.17.0"}


def test_locked_state_update_creates_lock_file_with_restricted_permissions(
    fake_uv,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Confirm that _locked_state_update creates a .lock file with 0o600 permissions."""
    state_path = tmp_path / "state.json"
    lock_path = state_path.with_suffix(".lock")
    monkeypatch.setattr(fake_uv, "STATE_PATH", state_path)

    fake_uv._locked_state_update(lambda _: False)

    assert lock_path.exists()
    assert not state_path.exists()
    assert oct(stat.S_IMODE(lock_path.stat().st_mode)) == "0o600"


def test_locked_state_update_serialises_concurrent_writes(
    fake_uv,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Verify that concurrent _locked_state_update calls are serialised."""
    monkeypatch.setattr(fake_uv, "STATE_PATH", tmp_path / "state.json")

    holding = threading.Event()  # first thread signals it holds the lock
    proceed = threading.Event()  # test signals first thread to release
    blocked = threading.Event()

    def slow_insert(state: dict[str, str]) -> bool:
        """Hold the lock while recording the first tool."""
        state["ansible"] = "2.17.0"
        holding.set()  # signal: lock is now held
        proceed.wait(timeout=HANG_TIMEOUT_SECS)  # block until test releases it
        return True

    def insert_second_tool(state: dict[str, str]) -> bool:
        """Record when the second writer obtains the lock."""
        blocked.set()
        state["ruff"] = "1.0.0"
        return True

    first = threading.Thread(target=fake_uv._locked_state_update, args=(slow_insert,))
    first.start()
    assert holding.wait(timeout=HANG_TIMEOUT_SECS), (
        "first thread did not acquire the lock"
    )

    second = threading.Thread(
        target=fake_uv._locked_state_update,
        args=(insert_second_tool,),
    )
    second.start()
    # Give the second thread time to attempt lock acquisition - it must block
    second.join(timeout=0.2)
    assert second.is_alive(), (
        "second thread acquired the lock before the first released it"
    )
    assert not blocked.is_set(), "second thread callback ran before lock release"

    # Release the first thread and wait for both to complete
    proceed.set()
    first.join(timeout=HANG_TIMEOUT_SECS)
    second.join(timeout=HANG_TIMEOUT_SECS)

    assert not first.is_alive(), "first thread did not complete after lock release"
    assert not second.is_alive(), "second thread did not complete after lock release"
    assert blocked.is_set(), "second thread callback did not run after lock release"

    assert fake_uv._read_installed_tools() == {
        "ansible": "2.17.0",
        "ruff": "1.0.0",
    }


def test_tool_list_output_format(
    fake_uv,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    capsys,
) -> None:
    """Emit sorted '{name} v{version}' lines for every installed tool."""
    state_path = tmp_path / "state.json"
    monkeypatch.setattr(fake_uv, "STATE_PATH", state_path)
    fake_uv._write_installed_tools({
        "ruff": "0.4.1",
        "ansible": "2.17.0",
        "molecule": "6.0.0",
    })

    # Invoke main() with a fake argv.
    import sys as _sys

    monkeypatch.setattr(_sys, "argv", ["fake-uv", "tool", "list"])
    exit_code = fake_uv.main()

    assert exit_code == 0, "fake uv tool list should exit successfully"
    captured = capsys.readouterr()
    assert captured.out == ("ansible v2.17.0\nmolecule v6.0.0\nruff v0.4.1\n"), (
        "fake uv tool list should print every installed tool in sorted order"
    )


def test_tool_dir_reports_configured_root(
    fake_uv: FakeUvModule,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Return the configured fake tool root for receipt discovery."""
    monkeypatch.setenv("UV_FAKE_LOG", str(tmp_path / "commands.jsonl"))
    monkeypatch.setattr(fake_uv, "TOOL_ROOT", tmp_path / "tools")
    monkeypatch.setattr(fake_uv.sys, "argv", ["fake-uv", "tool", "dir"])

    assert fake_uv.main() == 0, "fake uv tool dir should exit successfully"
    assert capsys.readouterr().out == f"{tmp_path / 'tools'}\n", (
        "fake uv tool dir should print the configured tool root"
    )


def test_tool_dir_query_writes_only_the_invocation_log(
    fake_uv: FakeUvModule,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Keep ``tool dir`` read-only apart from the fixture's invocation log.

    The log is the fixture's purpose: Molecule asserts which uv commands the
    role ran. The query must still leave the state file, its lock, the shim
    directory and the tool root untouched, even when none of them exist yet.
    """
    log_path = tmp_path / "commands.jsonl"
    monkeypatch.setenv("UV_FAKE_LOG", str(log_path))
    monkeypatch.setattr(fake_uv, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(fake_uv, "TOOL_DIR", tmp_path / "bin")
    monkeypatch.setattr(fake_uv, "TOOL_ROOT", tmp_path / "tools")
    monkeypatch.setattr(fake_uv.sys, "argv", ["fake-uv", "tool", "dir"])

    assert fake_uv.main() == 0, "fake uv tool dir should exit successfully"

    assert sorted(path.name for path in tmp_path.iterdir()) == ["commands.jsonl"], (
        "tool dir should create only the invocation log"
    )
    assert log_path.read_text(encoding="utf-8").count("\n") == 1, (
        "tool dir should append exactly one log entry"
    )


def test_git_donkey_install_writes_receipt_and_manual_pages(
    fake_uv: FakeUvModule,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Model the PyPI wheel's receipt and section-one manual pages."""
    tool_root = tmp_path / "tools"
    monkeypatch.setattr(fake_uv, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(fake_uv, "TOOL_DIR", tmp_path / "bin")
    monkeypatch.setattr(fake_uv, "TOOL_ROOT", tool_root)

    fake_uv._install_tool(["tool", "install", "git-donkey"])

    receipt = (tool_root / "git-donkey/uv-receipt.toml").read_text(encoding="utf-8")
    assert receipt.startswith(
        '[tool]\nrequirements = [{ name = "git-donkey" }]\n'
    ), (
        "the git-donkey receipt should record the PyPI package requirement"
    )
    man_dir = tool_root / "git-donkey/share/man/man1"
    assert {page.name for page in man_dir.glob("*.1")} == set(
        fake_uv.GIT_DONKEY_MANPAGES
    ), f"the git-donkey install should create every manual page under {man_dir}"


def test_git_install_receipt_records_source(
    fake_uv: FakeUvModule,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Expose legacy Git provenance for the role's migration check."""
    tool_root = tmp_path / "tools"
    monkeypatch.setattr(fake_uv, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(fake_uv, "TOOL_DIR", tmp_path / "bin")
    monkeypatch.setattr(fake_uv, "TOOL_ROOT", tool_root)

    fake_uv._install_tool([
        "tool",
        "install",
        "git+https://github.com/leynos/lading/",
    ])

    receipt = (tool_root / "lading/uv-receipt.toml").read_text(encoding="utf-8")
    assert 'name = "lading", git = "https://github.com/leynos/lading"' in receipt


def test_tool_name_from_git_url_strips_repository_suffix(fake_uv) -> None:
    """Derive the executable shim name from a uv Git repository target."""
    assert (
        fake_uv._tool_name_from_target(
            "git+https://github.com/leynos/post-turn-quality-stop-hook.git"
        )
        == "post-turn-quality-stop-hook"
    )


# ---------------------------------------------------------------------------
# Property-based tests (Hypothesis)
# ---------------------------------------------------------------------------

_installed_tools_st = st.dictionaries(
    keys=_tool_text,
    values=_tool_text,
    max_size=10,
)


@given(tools=_installed_tools_st)
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
def test_prop_write_read_round_trips(
    fake_uv: FakeUvModule, tools: dict[str, str]
) -> None:
    """Confirm _write_installed_tools round-trips any valid tool mapping."""

    def run(_state_path: Path) -> dict[str, str]:
        """Write and read fake uv state in isolation."""
        fake_uv._write_installed_tools(tools)
        return fake_uv._read_installed_tools()

    assert isolated(fake_uv, run) == tools


@given(tools=_installed_tools_st)
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
def test_prop_write_always_sets_restricted_permissions(
    fake_uv: FakeUvModule, tools: dict[str, str]
) -> None:
    """Confirm _write_installed_tools always restricts the state file to 0o600."""

    def run(state_path: Path) -> str:
        """Write fake uv state and return the resulting file mode."""
        fake_uv._write_installed_tools(tools)
        return oct(stat.S_IMODE(state_path.stat().st_mode))

    assert isolated(fake_uv, run) == "0o600"


@given(initial=_installed_tools_st, additions=_installed_tools_st)
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
def test_prop_locked_update_preserves_all_writes(
    fake_uv: FakeUvModule,
    initial: dict[str, str],
    additions: dict[str, str],
) -> None:
    """Confirm _locked_state_update merges additions without dropping prior state."""

    def run(_state_path: Path) -> dict[str, str]:
        """Merge additions into existing fake uv state."""
        fake_uv._write_installed_tools(initial)
        fake_uv._locked_state_update(lambda state: state.update(additions) or True)
        return fake_uv._read_installed_tools()

    assert isolated(fake_uv, run) == {**initial, **additions}


@given(initial=_installed_tools_st)
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
def test_prop_locked_update_lock_file_always_restricted(
    fake_uv: FakeUvModule, initial: dict[str, str]
) -> None:
    """Confirm _locked_state_update always creates the lock file with 0o600."""

    def run(state_path: Path) -> str:
        """Update fake uv state and return the lock file mode."""
        fake_uv._locked_state_update(lambda state: state.update(initial) or True)
        lock_path = state_path.with_suffix(".lock")
        return oct(stat.S_IMODE(lock_path.stat().st_mode))

    assert isolated(fake_uv, run) == "0o600"


@given(
    target=st.one_of(
        _tool_name_st,
        st.builds(
            lambda name, version: f"{name}=={version}", _tool_name_st, _tool_name_st
        ),
        st.builds(
            lambda owner, repo, suffix: (
                f"git+https://example.test/{owner}/{repo}{suffix}"
            ),
            _tool_name_st,
            _tool_name_st,
            st.sampled_from(("", "/", ".git", ".git/")),
        ),
        st.builds(
            lambda dirname, name: f"/fake-root/{dirname}==ignored/{name}",
            _tool_name_st,
            _tool_name_st,
        ),
    )
)
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
def test_prop_tool_name_from_target_normalizes_install_targets(
    fake_uv: FakeUvModule, target: str
) -> None:
    """Normalize uv targets to stable executable names."""
    tool_name = fake_uv._tool_name_from_target(target)
    expected = (
        target
        .rstrip("/")
        .rsplit("/", maxsplit=1)[-1]
        .split("==", maxsplit=1)[0]
        .removesuffix(".git")
    )
    assert tool_name == expected, (
        f"expected fake uv target {target!r} to normalize to {expected!r}"
    )
