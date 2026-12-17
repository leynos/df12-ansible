"""Qualify that Rust Glancer replaces rust-analyzer in a real Claude Code.

This module is deliberately not named ``test_*.py``; ``tests/conftest.py``
excludes it from the default unit gate, because it needs the network, the real
``claude`` command and a Rust toolchain. Run it with::

    make test-rust-glancer-qualification

The goal it proves: after the role switches Claude Code to Rust Glancer, a fresh
session has exactly one Rust language server, and it is Glancer. Each test builds
a throwaway home the way a user's Claude Code would have it, installs the role's
Rust Glancer plugin over it, and starts a fresh headless session whose ``PATH``
begins with a ``rust-analyzer`` script that records every start. Rust Glancer
must serve the lookup, and the script's log must stay empty.

Control tests show the script would have caught a rust-analyzer start, and show
which settings a repository can use to switch rust-analyzer back on.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from rust_glancer_displacement_support import (
    DIRECTORY,
    OFFICIAL,
    audit,
    enabled_plugins,
    install_other_marketplace_plugin,
    install_rust_analyzer,
    write_shim,
)
from rust_glancer_model_stub import ToolStep
from rust_glancer_qualification_support import (
    TRANSIENT_MARKERS,
    apply_role,
    prepare_claude_home,
    tool_path,
    write_workspace,
)
from rust_glancer_session_support import (
    DEFINITION,
    Session,
    lookup,
    run_session,
)

LOOKED_UP = "src/lib.rs:2:8"


@pytest.fixture(scope="module", autouse=True)
def _require_tools() -> None:
    """Skip the module unless the tools it drives are present."""
    missing = [
        name
        for name in ("claude", "ansible-playbook", "cargo", "git")
        if not tool_path(name)
    ]
    if missing:
        pytest.skip(f"qualification needs {', '.join(missing)} on PATH")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """Provide a throwaway home directory, never the operator's own."""
    directory = tmp_path / "home"
    directory.mkdir()
    assert directory != Path.home(), "the qualification must not use the real home"
    prepare_claude_home(directory)
    return directory


@pytest.fixture
def shim(tmp_path: Path) -> Path:
    """Provide a ``rust-analyzer`` script that records every start."""
    return write_shim(tmp_path / "shim")


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """Provide the two-file Cargo package the lookups run against."""
    return write_workspace(tmp_path / "workspace")


def _lookups() -> list[ToolStep]:
    """Script the LSP tool's discovery and one cross-file definition lookup."""
    return [ToolStep("ToolSearch", {"query": "select:LSP"}), lookup(DEFINITION)]


def _session(home: Path, workspace: Path, shim: Path) -> Session:
    """Run the scripted lookups in a fresh process with the shim first on PATH."""
    return run_session(home, workspace, _lookups(), shim_dir=shim)


def _definition(session: Session) -> str:
    """Return the last go-to-definition result of a session."""
    texts = [r.text for r in session.results if r.step.tool == "LSP"]
    return texts[-1] if texts else ""


def _assert_only_glancer_served(session: Session, *, glancer_alive: bool) -> None:
    """Assert Glancer answered and rust-analyzer never started."""
    assert session.returncode == 0, session.stderr
    definition = _definition(session)
    assert LOOKED_UP in definition, (
        f"Rust Glancer did not answer the lookup: {definition!r}"
    )
    assert glancer_alive, "no Rust Glancer server was alive when the lookup returned"
    assert session.rust_analyzer_starts == 0, (
        "a rust-analyzer server was started by the session"
    )
    assert session.rust_analyzer_seen == 0, (
        "a rust-analyzer process was alive during the session"
    )


def _glancer_was_alive(session: Session) -> bool:
    """Say whether a Glancer server was alive at every answered lookup."""
    answered = [
        servers
        for result, servers in zip(
            session.results, session.servers_at_result, strict=True
        )
        if result.step.tool == "LSP"
        and not any(marker in result.text for marker in TRANSIENT_MARKERS)
    ]
    return bool(answered) and all(answered)


@pytest.mark.parametrize("marketplace", [OFFICIAL, DIRECTORY])
def test_glancer_replaces_an_enabled_rust_analyzer_plugin(
    home: Path, workspace: Path, shim: Path, marketplace: str
) -> None:
    """The real plugin, enabled under either marketplace name, is switched off."""
    plugin_id = install_rust_analyzer(home, marketplace)
    assert enabled_plugins(home)[plugin_id] is True, "the setup must enable the plugin"

    applied = apply_role(home, "rust_glancer")
    session = _session(home, workspace, shim)

    assert applied.returncode == 0, applied.output
    assert enabled_plugins(home)[plugin_id] is False, (
        "the rust-analyzer plugin must be disabled in the user's settings"
    )
    _assert_only_glancer_served(session, glancer_alive=_glancer_was_alive(session))


def test_glancer_replaces_a_rust_analyzer_plugin_from_an_unknown_marketplace(
    home: Path, workspace: Path, shim: Path
) -> None:
    """A plugin the role has no name for is found by what it declares."""
    plugin_id = install_other_marketplace_plugin(home)

    applied = apply_role(home, "rust_glancer")
    session = _session(home, workspace, shim)

    assert applied.returncode == 0, applied.output
    assert enabled_plugins(home)[plugin_id] is False, (
        "the plugin from the unknown marketplace must be disabled"
    )
    _assert_only_glancer_served(session, glancer_alive=_glancer_was_alive(session))


def test_glancer_is_the_only_server_when_rust_analyzer_was_never_installed(
    home: Path, workspace: Path, shim: Path
) -> None:
    """A home with no rust-analyzer plugin ends with it explicitly off."""
    applied = apply_role(home, "rust_glancer")
    session = _session(home, workspace, shim)

    plugins = enabled_plugins(home)
    assert applied.returncode == 0, applied.output
    assert plugins["rust-analyzer-lsp@claude-plugins-official"] is False, (
        "the official marketplace's rust-analyzer plugin must end up disabled"
    )
    assert plugins["rust-analyzer-lsp@anthropic-plugin-directory"] is False, (
        "the built-in directory's rust-analyzer plugin must end up disabled"
    )
    _assert_only_glancer_served(session, glancer_alive=_glancer_was_alive(session))


def test_an_enabled_plugin_the_role_cannot_identify_stops_the_run(home: Path) -> None:
    """Nothing changes when an enabled plugin might be a Rust server."""
    settings = home / ".claude/settings.json"
    settings.parent.mkdir()
    settings.write_text(
        json.dumps({"enabledPlugins": {"mystery@nowhere": True}}), encoding="utf-8"
    )
    before = settings.read_text(encoding="utf-8")

    applied = apply_role(home, "rust_glancer")

    assert applied.returncode != 0, applied.output
    assert "mystery@nowhere" in applied.output, (
        "the refusal must name the plugin it could not identify"
    )
    assert settings.read_text(encoding="utf-8") == before, (
        "a refused run must leave the user's settings as they were"
    )
    assert not (home / ".local/bin/rust-glancer").exists(), (
        "the executable must not be installed when the run is refused"
    )


def test_rollback_makes_rust_analyzer_the_server_again(
    home: Path, workspace: Path, shim: Path
) -> None:
    """The escape route: after rollback a session starts rust-analyzer, not Glancer."""
    plugin_id = install_rust_analyzer(home, DIRECTORY)
    assert apply_role(home, "rust_glancer").returncode == 0, (
        "the setup run of the role must succeed"
    )

    rolled_back = apply_role(home, "rust_analyzer")
    session = _session(home, workspace, shim)

    assert rolled_back.returncode == 0, rolled_back.output
    assert enabled_plugins(home)[plugin_id] is True, (
        "rollback must enable the plugin the user had enabled"
    )
    assert session.rust_analyzer_starts > 0, "rust-analyzer was not started"
    assert not any(session.servers_at_result), "a Rust Glancer server was started"


def test_the_shim_would_have_caught_rust_analyzer(
    home: Path, workspace: Path, shim: Path
) -> None:
    """Negative control: with the role not applied, rust-analyzer starts."""
    install_rust_analyzer(home, DIRECTORY)

    session = _session(home, workspace, shim)

    assert session.rust_analyzer_starts > 0, (
        "the start recorder is blind: it missed an enabled rust-analyzer plugin"
    )


@pytest.mark.parametrize("name", ["settings.json", "settings.local.json"])
def test_a_repository_can_switch_rust_analyzer_back_on_and_the_audit_finds_it(
    home: Path, workspace: Path, shim: Path, name: str
) -> None:
    """Project and local settings override the user's, and the audit reports them."""
    plugin_id = install_rust_analyzer(home, DIRECTORY)
    assert apply_role(home, "rust_glancer").returncode == 0, (
        "the setup run of the role must succeed"
    )
    project = workspace / ".claude" / name
    project.parent.mkdir()
    project.write_text(
        json.dumps({"enabledPlugins": {plugin_id: True}}), encoding="utf-8"
    )

    session = _session(home, workspace, shim)
    report = audit(home, [project])

    assert session.rust_analyzer_starts > 0, (
        f"a repository's {name} no longer overrides the user's settings"
    )
    assert plugin_id in report["serving_rust"], (
        f"the audit did not report {plugin_id} from {name}: {report}"
    )
    assert plugin_id not in audit(home, [])["serving_rust"], (
        "the user's own settings must not report it once the role has run"
    )
