"""Behavioural tests for the scripts that the subagent manifest declares.

The ``agent_tools`` role installs the entries of the manifest's optional
``agent_tools_subagent_scripts`` list from the checkout the manifest comes from.
These tests run the role's own tasks, taken from ``tasks/main.yml`` in their
order, through ansible-runner against a temporary home directory.
"""

from __future__ import annotations

import pytest
from agent_tools_subagent_scripts_harness import (
    MANIFEST_SCRIPTS,
    SCRIPT_SOURCES,
    ScriptsHost,
    make_host,
    run_captured,
)
from conftest import AGENT_TOOLS_TASKS
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks


@pytest.fixture(name="host")
def fixture_host(tmp_path_factory: pytest.TempPathFactory) -> ScriptsHost:
    """Return a managed home with a helper checkout declaring three scripts."""
    return make_host(tmp_path_factory.mktemp("scripts"))


def test_declared_scripts_are_installed_with_their_modes(host: ScriptsHost) -> None:
    """Executables are 0755 and libraries 0644, and a script finds its library."""
    host.write_manifest(MANIFEST_SCRIPTS)

    run = host.run()

    assert run.rc == 0, run.failures
    assert host.mode("fixture-script") == 0o755, "executables must be 0755"
    assert host.mode("fixture-lib") == 0o644, "libraries must be 0644"
    assert run_captured(host.bin_dir / "fixture-script") == "library-loaded\n", (
        "the installed script must load the library installed beside it"
    )


def test_second_run_changes_nothing(host: ScriptsHost) -> None:
    """A converged home reports no change on the next run."""
    host.write_manifest(MANIFEST_SCRIPTS)
    assert host.run().rc == 0, "the first run must converge"

    run = host.run()

    assert run.rc == 0, run.failures
    assert run.changed == 0, "a second run must report no change"
    assert run.changed_items == frozenset(), "no script may be copied or removed again"


def test_an_outdated_install_is_refreshed(host: ScriptsHost) -> None:
    """Stale content and drifted modes are replaced from the checkout."""
    host.write_manifest(MANIFEST_SCRIPTS)
    host.bin_dir.mkdir(parents=True)
    script, library = host.bin_dir / "fixture-script", host.bin_dir / "fixture-lib"
    script.write_text("stale\n", encoding="utf-8")
    script.chmod(0o600)
    library.write_text(SCRIPT_SOURCES["fixture-lib"], encoding="utf-8")
    library.chmod(0o755)

    run = host.run()

    assert run.rc == 0, run.failures
    assert script.read_text(encoding="utf-8") == SCRIPT_SOURCES["fixture-script"], (
        "the installed script must follow the checkout"
    )
    assert host.mode("fixture-script") == 0o755, "the script's mode must be repaired"
    assert host.mode("fixture-lib") == 0o644, "the library's mode must be repaired"


def test_absent_scripts_are_removed_and_other_files_kept(host: ScriptsHost) -> None:
    """Only the retired name is removed from the owner's bin directory."""
    host.write_manifest(MANIFEST_SCRIPTS)
    host.bin_dir.mkdir(parents=True)
    (host.bin_dir / "fixture-retired").write_text("stale\n", encoding="utf-8")
    (host.bin_dir / "unrelated-tool").write_text("mine\n", encoding="utf-8")

    run = host.run()

    assert run.rc == 0, run.failures
    assert not (host.bin_dir / "fixture-retired").exists(), "retired script remains"
    assert (host.bin_dir / "unrelated-tool").read_text(encoding="utf-8") == "mine\n", (
        "files the manifest does not name must be left alone"
    )


def test_retired_symlink_is_removed_without_its_target(host: ScriptsHost) -> None:
    """A retired name that is a link loses the link and keeps the target."""
    host.write_manifest([{"name": "fixture-retired", "state": "absent"}])
    host.bin_dir.mkdir(parents=True)
    target = host.home / "kept"
    target.write_text("kept\n", encoding="utf-8")
    (host.bin_dir / "fixture-retired").symlink_to(target)

    run = host.run()

    assert run.rc == 0, run.failures
    assert not (host.bin_dir / "fixture-retired").is_symlink(), "link remains"
    assert target.read_text(encoding="utf-8") == "kept\n", "target was touched"


@pytest.mark.parametrize(
    "scripts",
    [pytest.param(None, id="no_key"), pytest.param([], id="empty_list")],
)
def test_manifest_without_scripts_installs_nothing(
    host: ScriptsHost, scripts: list[object] | None
) -> None:
    """A checkout from before the key existed converges and adds no file."""
    host.write_manifest(scripts)

    run = host.run()

    assert run.rc == 0, run.failures
    assert host.script_names() == set(), "no script may be installed"


def test_missing_source_fails_before_any_script_write(host: ScriptsHost) -> None:
    """The failure names the script and the checkout, and nothing is written."""
    host.write_manifest([*MANIFEST_SCRIPTS, {"name": "fixture-missing"}])

    run = host.run()

    assert run.rc != 0, "a missing source must fail the play"
    assert "fixture-missing" in run.failures, run.failures
    assert str(host.checkout) in run.failures, run.failures
    assert not host.bin_dir.exists(), "nothing may be written before the check"


@pytest.mark.parametrize(
    "name", ["fixture-retired", "fixture-script"], ids=["absent", "present"]
)
def test_destination_directory_fails_before_any_script_write(
    host: ScriptsHost, name: str
) -> None:
    """A directory holding a script's name is refused, and left as it was."""
    host.write_manifest(MANIFEST_SCRIPTS)
    (host.bin_dir / name / "data").mkdir(parents=True)

    run = host.run()

    assert run.rc != 0, "a directory at a script's path must fail the play"
    assert name in run.failures, run.failures
    assert [path.name for path in (host.bin_dir / name).iterdir()] == ["data"], (
        "the directory must be neither removed nor copied into"
    )
    assert {path.name for path in host.bin_dir.iterdir()} == {name}, (
        "nothing may be written beside it"
    )


def test_directory_source_fails_before_any_script_write(host: ScriptsHost) -> None:
    """A source must be a file, and the refusal names it and the checkout."""
    host.write_manifest([*MANIFEST_SCRIPTS, {"name": "fixture-dir"}])
    (host.checkout / "agents/scripts/fixture-dir").mkdir()

    run = host.run()

    assert run.rc != 0, "a directory source must fail the play"
    assert "fixture-dir" in run.failures, run.failures
    assert str(host.checkout) in run.failures, run.failures
    assert not host.bin_dir.exists(), "nothing may be written before the check"


@pytest.mark.parametrize("link", ["leaf", "parent"])
def test_source_outside_the_checkout_fails_before_any_script_write(
    host: ScriptsHost, link: str
) -> None:
    """A link may not publish a file from outside the checkout."""
    host.write_manifest([{"name": "fixture-script"}])
    outside = host.root / "outside"
    outside.mkdir()
    (outside / "fixture-script").write_text("secret\n", encoding="utf-8")
    sources = host.checkout / "agents/scripts"
    if link == "leaf":
        (sources / "fixture-script").unlink()
        (sources / "fixture-script").symlink_to(outside / "fixture-script")
    else:
        sources.rename(host.checkout / "agents/unused")
        sources.symlink_to(outside)

    run = host.run()

    assert run.rc != 0, "a source outside the checkout must fail the play"
    assert "fixture-script" in run.failures, run.failures
    assert str(host.checkout) in run.failures, run.failures
    assert not host.bin_dir.exists(), "nothing may be written before the check"


def test_source_linked_within_a_linked_checkout_is_installed(
    host: ScriptsHost,
) -> None:
    """Links are fine while every one of them stays inside the checkout."""
    host.write_manifest([{"name": "fixture-lib"}])
    sources = host.checkout / "agents/scripts"
    (sources / "fixture-lib").rename(host.checkout / "real-lib")
    (sources / "fixture-lib").symlink_to("../../real-lib")
    host.checkout.rename(host.root / "moved")
    host.checkout.symlink_to(host.root / "moved")

    run = host.run()

    assert run.rc == 0, run.failures
    assert (host.bin_dir / "fixture-lib").is_file(), "the script must be installed"


def test_link_to_a_directory_is_refused_for_a_present_script(
    host: ScriptsHost,
) -> None:
    """A copy would write inside the linked directory."""
    host.write_manifest(MANIFEST_SCRIPTS)
    target = host.home / "kept"
    target.mkdir(parents=True)
    host.bin_dir.mkdir(parents=True)
    (host.bin_dir / "fixture-script").symlink_to(target)

    run = host.run()

    assert run.rc != 0, "a link to a directory must fail the play"
    assert "fixture-script" in run.failures, run.failures
    assert not list(target.iterdir()), "nothing may be written through the link"
    assert not (host.bin_dir / "fixture-lib").exists(), "a script was written"


def test_retired_link_to_a_directory_loses_only_the_link(host: ScriptsHost) -> None:
    """Retirement unlinks the name and leaves the directory alone."""
    host.write_manifest([{"name": "fixture-retired", "state": "absent"}])
    target = host.home / "kept"
    (target / "data").mkdir(parents=True)
    host.bin_dir.mkdir(parents=True)
    (host.bin_dir / "fixture-retired").symlink_to(target)

    run = host.run()

    assert run.rc == 0, run.failures
    assert not (host.bin_dir / "fixture-retired").is_symlink(), "link remains"
    assert (target / "data").is_dir(), "the target was touched"


def test_null_scripts_list_is_refused(host: ScriptsHost) -> None:
    """A key with no value is a mistake, not an empty list."""
    host.write_manifest([])
    manifest = host.checkout / "agents/subagents.yml"
    manifest.write_text(
        "agent_tools_subagents: []\nagent_tools_subagent_scripts:\n",
        encoding="utf-8",
    )

    run = host.run()

    assert run.rc != 0, "a null list must fail the play"
    assert "must be a list" in run.failures, run.failures


@pytest.mark.parametrize(
    "scripts",
    [
        pytest.param("fixture-script", id="not_a_list"),
        pytest.param({"name": "fixture-script"}, id="mapping"),
        pytest.param(["fixture-script"], id="entry_not_a_mapping"),
        pytest.param([{"kind": "library"}], id="no_name"),
        pytest.param([{"name": "../escape"}], id="path_in_name"),
        pytest.param([{"name": "Upper"}], id="upper_case_name"),
        pytest.param([{"name": "fixture-script\n"}], id="trailing_newline"),
        pytest.param([{"name": 7}], id="numeric_name"),
        pytest.param([{"name": "fixture-script", "mode": "0755"}], id="extra_field"),
        pytest.param([{"name": "fixture-script", "kind": "binary"}], id="bad_kind"),
        pytest.param([{"name": "fixture-script", "state": "gone"}], id="bad_state"),
        pytest.param(
            [{"name": "fixture-script"}, {"name": "fixture-script", "state": "absent"}],
            id="duplicate_name",
        ),
    ],
)
def test_invalid_declarations_fail_before_any_script_write(
    host: ScriptsHost, scripts: object
) -> None:
    """A malformed list stops the play before the bin directory exists."""
    host.write_manifest(scripts)

    run = host.run()

    assert run.rc != 0, f"{scripts!r} must be rejected"
    assert "agent_tools_subagent_scripts" in run.failures, run.failures
    assert not host.bin_dir.exists(), "nothing may be written before validation"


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


@pytest.mark.parametrize(
    ("check", "clone"),
    [
        pytest.param(False, True, id="real_run"),
        pytest.param(True, False, id="no_clone"),
    ],
)
def test_missing_checkout_still_fails(
    host: ScriptsHost, check: bool, clone: bool
) -> None:
    """Only a dry run that would clone may go on without the manifest."""
    run = host.run(check=check, clone=clone)

    assert run.rc != 0, "a missing checkout must fail"
    assert "agents/subagents.yml is missing" in run.failures, run.failures


def test_runtime_config_switch_governs_the_scripts(host: ScriptsHost) -> None:
    """Disabled runtime configuration installs and removes no script."""
    host.write_manifest(MANIFEST_SCRIPTS)
    host.bin_dir.mkdir(parents=True)
    (host.bin_dir / "fixture-retired").write_text("stale\n", encoding="utf-8")

    run = host.run(runtime_config=False)

    assert run.rc == 0, run.failures
    assert host.script_names() == {"fixture-retired"}, (
        "the switch must govern installation and removal"
    )


def test_scripts_are_checked_first_installed_early_and_retired_last() -> None:
    """The checks precede ``~/.local/bin`` writes; removal follows every agent render loop.

    This guards the role's wiring contract: the behavioural tests run only the
    script tasks, so nothing else holds them in place around the render loops.
    """
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    names = [task.get("name") for task in tasks]

    def position(name: str) -> int:
        """Return the index of the named task in ``main.yml``."""
        return names.index(find_yaml_task(tasks, name)["name"])

    checks = [
        position("Check the manifest's subagent scripts"),
        position("Check the subagent script paths"),
        position("Check the subagent script sources stay in the checkout"),
    ]
    install = position("Install the manifest's subagent scripts")
    retire = position("Remove retired subagent scripts")
    renders = [
        position("Configure Codex CLI subagents"),
        position("Configure Claude Code subagents"),
        position("Configure goose subagent recipes"),
        position("Configure Factory Droid subagents"),
    ]

    assert checks == sorted(checks), "each check relies on the one before it"
    assert checks[-1] < position(
        "Ensure ~/.local/bin directory exists for helper executables"
    ), "every check must precede the writes to ~/.local/bin"
    assert checks[-1] < install < min(renders), "install before any agent is rendered"
    assert retire > max(renders), "remove after all agents are rendered"
