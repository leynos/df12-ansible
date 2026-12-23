"""Helpers for the suite that proves Rust Glancer displaces rust-analyzer.

Each helper builds part of a throwaway home directory the way a user's Claude
Code would have it: the real rust-analyzer plugin installed through the real
``claude`` command, or a plugin of the same kind from a marketplace the role has
never heard of. None of them touches the operator's own configuration.
"""

from __future__ import annotations

import json
import shlex
import subprocess  # ruff: ignore[suspicious-subprocess-import] - runs claude and the helper
import sys
import typing as typ

from rust_glancer_qualification_support import (
    REPO_ROOT,
    claude_environment,
    tool_path,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

OFFICIAL = "claude-plugins-official"
DIRECTORY = "anthropic-plugin-directory"
RUST_ANALYZER_PLUGIN = "rust-analyzer-lsp"
HELPER = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/rust_glancer"
    / "files/rust_lsp_plugins.py"
)
SHIM = """\
#!/bin/sh
echo started >> {log}
exec {real} "$@"
"""
# A rust-analyzer plugin published by a marketplace the role has no special
# knowledge of: the same declaration, a different name.
OTHER_MARKETPLACE = "team-lsp-plugins"
OTHER_PLUGIN = "team-rust-server"


def write_shim(directory: Path) -> Path:
    """Write a ``rust-analyzer`` script that records every start.

    Parameters
    ----------
    directory : Path
        Where to put the script and its ``starts.log``.

    Returns
    -------
    Path
        The directory, to be placed first on ``PATH``.
    """
    directory.mkdir(parents=True)
    real = tool_path("rust-analyzer") or "true"
    script = directory / "rust-analyzer"
    script.write_text(
        SHIM.format(
            log=shlex.quote(str(directory / "starts.log")), real=shlex.quote(real)
        ),
        encoding="utf-8",
    )
    script.chmod(0o755)
    return directory


def claude_command(home: Path, *arguments: str) -> None:
    """Run a ``claude plugin ...`` subcommand against the throwaway home.

    Parameters
    ----------
    home : Path
        The throwaway home directory.
    *arguments : str
        The arguments after ``claude``.

    Raises
    ------
    RuntimeError
        If the command fails.
    """
    claude = tool_path("claude")
    if claude is None:
        message = "claude is not on PATH"
        raise RuntimeError(message)
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv
        [claude, *arguments],
        env=claude_environment(home, "http://127.0.0.1:9"),
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
        stdin=subprocess.DEVNULL,
    )
    if completed.returncode != 0:
        message = (
            f"claude {' '.join(arguments)} failed: {completed.stderr}{completed.stdout}"
        )
        raise RuntimeError(message)


def install_rust_analyzer(home: Path, marketplace: str) -> str:
    """Install the real rust-analyzer plugin, as a user would, and enable it.

    Parameters
    ----------
    home : Path
        The throwaway home.
    marketplace : str
        ``OFFICIAL`` (a GitHub marketplace the user added) or ``DIRECTORY``
        (Claude Code's built-in directory).

    Returns
    -------
    str
        The plugin identifier now enabled in the home's settings.
    """
    if marketplace == OFFICIAL:
        claude_command(
            home, "plugin", "marketplace", "add", "anthropics/claude-plugins-official"
        )
    plugin_id = f"{RUST_ANALYZER_PLUGIN}@{marketplace}"
    claude_command(home, "plugin", "install", plugin_id)
    return plugin_id


def install_other_marketplace_plugin(home: Path) -> str:
    """Enable a rust-analyzer-like plugin from an unknown directory marketplace.

    Parameters
    ----------
    home : Path
        The throwaway home directory.

    Returns
    -------
    str
        The plugin identifier now enabled in the home's settings.
    """
    market = home / "team-marketplace"
    (market / ".claude-plugin").mkdir(parents=True)
    server = {
        "rust-analyzer": {
            "command": "rust-analyzer",
            "extensionToLanguage": {".rs": "rust"},
        }
    }
    (market / ".claude-plugin/marketplace.json").write_text(
        json.dumps({
            "name": OTHER_MARKETPLACE,
            "owner": {"name": "team"},
            "plugins": [
                {
                    "name": OTHER_PLUGIN,
                    "source": "./plugins/" + OTHER_PLUGIN,
                    "strict": False,
                    "lspServers": server,
                }
            ],
        }),
        encoding="utf-8",
    )
    (market / "plugins" / OTHER_PLUGIN).mkdir(parents=True)
    plugin_id = f"{OTHER_PLUGIN}@{OTHER_MARKETPLACE}"
    settings = home / ".claude/settings.json"
    document = (
        json.loads(settings.read_text(encoding="utf-8")) if settings.exists() else {}
    )
    document.setdefault("enabledPlugins", {})[plugin_id] = True
    document.setdefault("extraKnownMarketplaces", {})[OTHER_MARKETPLACE] = {
        "source": {"source": "directory", "path": str(market)}
    }
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps(document), encoding="utf-8")
    return plugin_id


def enabled_plugins(home: Path) -> dict[str, object]:
    """Read ``enabledPlugins`` from the home's user settings.

    Parameters
    ----------
    home : Path
        The throwaway home directory.

    Returns
    -------
    dict[str, object]
        The mapping, empty when there is none.
    """
    path = home / ".claude/settings.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("enabledPlugins", {})


def audit(home: Path, project_settings: list[Path]) -> dict[str, list[str]]:
    """Run the role's helper over the user's and a project's settings.

    This is the command the users' guide gives for finding a repository that
    switches a Rust plugin back on.

    Parameters
    ----------
    home : Path
        The throwaway home directory.
    project_settings : list[Path]
        A repository's settings files, lowest precedence first. The helper
        receives the user settings file before them.

    Returns
    -------
    dict[str, list[str]]
        The helper's report.
    """
    arguments = [
        sys.executable,
        "-I",
        str(HELPER),
        "--config-dir",
        str(home / ".claude"),
        "--settings",
        str(home / ".claude/settings.json"),
    ]
    for path in project_settings:
        arguments += ["--settings", str(path)]
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv
        arguments, capture_output=True, text=True, check=True, timeout=60
    )
    return json.loads(completed.stdout)
