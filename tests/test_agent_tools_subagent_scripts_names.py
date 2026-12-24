"""Refusal of subagent scripts named like an executable the role uses.

These tests run the ``agent_tools`` tasks through
``agent_tools_subagent_scripts_harness.py``, with an executable of the role
already in ``~/.local/bin``, and require it to be left alone.
"""

from __future__ import annotations

import pytest
from agent_tools_subagent_scripts_harness import ScriptsHost, make_host


@pytest.fixture(name="host")
def fixture_host(tmp_path_factory: pytest.TempPathFactory) -> ScriptsHost:
    """Return a managed home with a helper checkout for one refused name."""
    return make_host(tmp_path_factory.mktemp("scripts"))


@pytest.mark.parametrize("state", ["present", "absent"])
@pytest.mark.parametrize(
    "name",
    [
        pytest.param("get-pr", id="helper"),
        pytest.param("claude", id="agent_executable"),
        pytest.param("codegraph-mcp", id="launcher"),
        pytest.param("playwright-mcp-podman", id="wrapper"),
    ],
)
def test_a_name_the_role_uses_is_refused(
    host: ScriptsHost, name: str, state: str
) -> None:
    """A script may neither replace nor remove an executable the role uses."""
    host.write_manifest([{"name": name, "state": state}])
    source = host.checkout / "agents/scripts" / name
    source.write_text("#!/bin/sh\necho script\n", encoding="utf-8")
    host.bin_dir.mkdir(parents=True)
    installed = host.bin_dir / name
    installed.write_text("#!/bin/sh\necho role\n", encoding="utf-8")

    run = host.run()

    assert run.rc != 0, f"{name} ({state}) must be refused"
    assert name in run.failures, run.failures
    assert "already uses" in run.failures, run.failures
    assert installed.read_text(encoding="utf-8") == "#!/bin/sh\necho role\n", (
        "the role's own executable was touched"
    )


@pytest.mark.parametrize("state", ["present", "absent"])
@pytest.mark.parametrize(
    ("variable", "name"),
    [
        ("agent_tools_codegraph_launcher_path", "codegraph-mcp"),
        ("agent_tools_playwright_wrapper_path", "playwright-mcp-podman"),
    ],
)
def test_a_launcher_name_is_refused_when_its_path_is_a_directory(
    host: ScriptsHost, variable: str, name: str, state: str
) -> None:
    """Ansible would then write the launcher into the directory by its own name."""
    host.write_manifest([{"name": name, "state": state}])
    (host.checkout / "agents/scripts" / name).write_text("script\n", encoding="utf-8")
    host.bin_dir.mkdir(parents=True)
    launcher = host.bin_dir / name
    launcher.write_text("launcher\n", encoding="utf-8")

    run = host.run(overrides={variable: str(host.bin_dir)})

    assert run.rc != 0, f"{name} ({state}) must be refused"
    assert "already uses" in run.failures, run.failures
    assert launcher.read_text(encoding="utf-8") == "launcher\n", (
        "the launcher was touched"
    )


@pytest.mark.parametrize("state", ["present", "absent"])
@pytest.mark.parametrize(
    "variable",
    ["agent_tools_codegraph_launcher_path", "agent_tools_playwright_wrapper_path"],
)
@pytest.mark.parametrize(
    "directory",
    [
        pytest.param(".local/bin", id="plain"),
        pytest.param(".local/bin/.", id="dot"),
        pytest.param(".local/../.local/bin", id="parent"),
        pytest.param("linked-bin", id="linked_directory"),
    ],
)
def test_a_configured_launcher_name_is_refused(
    host: ScriptsHost, directory: str, variable: str, state: str
) -> None:
    """The name is taken however the launcher's directory is written."""
    host.write_manifest([{"name": "fixture-script", "state": state}])
    host.bin_dir.mkdir(parents=True)
    (host.home / "linked-bin").symlink_to(host.bin_dir)
    launcher = host.bin_dir / "fixture-script"
    launcher.write_text("launcher\n", encoding="utf-8")

    run = host.run(overrides={variable: f"{host.home}/{directory}/fixture-script"})

    assert run.rc != 0, f"{directory} ({state}) must be refused"
    assert "already uses" in run.failures, run.failures
    assert launcher.read_text(encoding="utf-8") == "launcher\n", (
        "the launcher was touched"
    )
