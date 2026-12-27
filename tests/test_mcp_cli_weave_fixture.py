"""Contracts for the MCP CLI fixture's stateful Cargo command log.

The scenario proves the role repaired each Weave crate exactly once by
decoding the fake Cargo JSON Lines log and comparing argument vectors. These
tests keep that protocol structural: the fake Cargo must record one JSON
object per invocation, and the verify play must compare decoded ``argv``
arrays rather than joined command strings.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import typing as typ
from pathlib import Path

import pytest
from test_yaml_task_utils import (
    find_yaml_task,
    load_yaml_tasks,
    play_tasks,
    task_module,
)

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = (
    ROOT / "ansible/ansible_collections/df12/workstation/roles/mcp_cli/molecule/rocky10"
)
PREPARE = SCENARIO / "prepare.yml"
VERIFY = SCENARIO / "verify.yml"
VERIFY_WEAVE = SCENARIO / "verify-weave.yml"
FAKE_CARGO = SCENARIO / "files/fake-cargo.py"
FAKE_CARGO_TASK = "Install fake cargo for the mcp CLI integration fixture"
MCP_INSTALL_TASK = "Assert fake Cargo installed the tagged mcp CLI"
LEGACY_REMOVAL_TASK = "Assert legacy Cargo agent-browser was removed exactly once"
WEAVE_GIT_URL = "https://github.com/Ataraxy-Labs/weave.git"
MCP_GIT_URL = "https://github.com/avelino/mcp.git"
FAKE_CARGO_LOG_NAME = "mcp-cli-fake-cargo.log"
FAKE_CARGO_STATE_NAME = "mcp-cli-fake-cargo-state.json"
# A path inside the Molecule container, so it does not follow the host's TMPDIR.
FAKE_CARGO_LOG_PATH = f"/tmp/{FAKE_CARGO_LOG_NAME}"  # ruff: ignore[hardcoded-temp-file] - in the container


def _fake_cargo_task() -> dict[str, object]:
    """Return the fixture task that installs the fake Cargo executable."""
    return find_yaml_task(play_tasks(PREPARE), FAKE_CARGO_TASK)


def _assertion_text(path: Path, task_name: str) -> str:
    """Return the joined assertion expressions of an assert task."""
    task = find_yaml_task(play_tasks(path), task_name)
    config = task_module(task, "ansible.builtin.assert")
    return " ".join(typ.cast("list[str]", config["that"]))


def _run_fake_cargo(
    state_path: Path, log_path: Path, argv: list[str]
) -> subprocess.CompletedProcess[str]:
    """Run the fixture with isolated state and return its completed process."""
    environment = {
        **os.environ,
        "MCP_CLI_FAKE_CARGO_STATE": str(state_path),
        "MCP_CLI_FAKE_CARGO_LOG": str(log_path),
    }
    return subprocess.run(
        [sys.executable, str(FAKE_CARGO), *argv],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )


def test_fake_cargo_removes_the_seeded_legacy_agent_browser(tmp_path: Path) -> None:
    """Model legacy removal as a state transition observed by later queries.

    The fixture initially reports the seeded legacy package, removes it after
    the role's exact uninstall argv, and preserves unrelated records.
    """
    state_path = tmp_path / FAKE_CARGO_STATE_NAME
    log_path = tmp_path / FAKE_CARGO_LOG_NAME
    state_path.write_text(
        """{
  \"legacy_agent_browser\": true,
  \"mcp_installed\": false,
  \"weave_cli_source\": \"https://github.com/example/weave.git?tag=v0.7.1#0000000\",
  \"weave_driver_source\": \"https://github.com/example/weave.git?tag=v0.7.1#0000000\"
}\n""",
        encoding="utf-8",
    )

    initial = _run_fake_cargo(state_path, log_path, ["install", "--list"])
    _run_fake_cargo(
        state_path,
        log_path,
        ["uninstall", "--package", "agent-browser"],
    )
    final = _run_fake_cargo(state_path, log_path, ["install", "--list"])

    assert "agent-browser v0.0.0:" in initial.stdout.splitlines(), (
        "the scenario must begin with the migration's legacy Cargo package"
    )
    assert "agent-browser v0.0.0:" not in final.stdout.splitlines(), (
        "a later package query must observe the fixture uninstall"
    )
    for package in ("cargo-nextest v0.0.0:", "weave-cli v0.7.1"):
        assert package in initial.stdout, (
            f"the initial package listing must retain {package!r}"
        )
        assert package in final.stdout, (
            f"the final package listing must retain {package!r}"
        )
    command_entries = [
        json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()
    ]
    assert [entry["argv"] for entry in command_entries].count([
        "uninstall",
        "--package",
        "agent-browser",
    ]) == 1, "the fake Cargo log must record the exact uninstall argv once"


def test_prepare_installs_the_stateful_fake_cargo_fixture() -> None:
    """Prepare must seed the state and install the executable used by converge."""
    task = _fake_cargo_task()
    module = task_module(task, "ansible.builtin.copy")
    assert module["src"] == "fake-cargo.py", (
        "prepare must install the tested stateful fixture instead of inline Cargo"
    )
    state_task = find_yaml_task(
        play_tasks(PREPARE), "Seed fake Cargo legacy package state"
    )
    state = task_module(state_task, "ansible.builtin.copy")
    assert Path(typ.cast("str", state["dest"])).name == FAKE_CARGO_STATE_NAME, (
        "prepare must seed the fixture state beside its stable lock"
    )
    assert '"legacy_agent_browser": true' in typ.cast("str", state["content"]), (
        "the state seed must expose the legacy package to first converge"
    )


def test_fake_cargo_records_argument_boundaries() -> None:
    """The fixture command log must preserve each supplied argument boundary."""
    argv = [
        "install",
        "--git",
        WEAVE_GIT_URL,
        "--root",
        "/root/.cargo path with spaces",
        "weave-cli",
    ]
    script = FAKE_CARGO.read_text(encoding="utf-8")
    assert 'json.dumps({"argv": argv})' in script, (
        "the fake Cargo log must encode argv as a JSON array"
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            'import json, sys; print(json.dumps({"argv": sys.argv[1:]}))',
            *argv,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    lines = result.stdout.splitlines()
    assert len(lines) == 1, "each invocation must log exactly one JSON object"
    assert json.loads(lines[0]) == {"argv": argv}, (
        "the logged argv must preserve every original argument"
    )


@pytest.mark.parametrize(
    "host",
    [
        "",
        # A host whose /tmp cannot be used, so that Python would choose another.
        "tempfile._candidate_tempdir_list = lambda: ['/var/tmp']",
    ],
    ids=["this-host", "a-host-without-tmp"],
)
def test_fake_cargo_logs_to_the_shared_path_in_the_container(host: str) -> None:
    """The fixture's own default is the path that the verify plays read.

    No play names a log path for the fixture, so it writes to its default, which
    follows the temporary directory. The child is given the container's choice
    of that directory, so that the host's variables and filesystem have no say.
    """
    named = [
        play.name
        for play in SCENARIO.glob("*.yml")
        if "MCP_CLI_FAKE_CARGO_LOG" in play.read_text(encoding="utf-8")
    ]
    assert not named, f"a play that sets the log path needs its own check: {named}"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "\n".join([
                "import runpy, sys, tempfile",
                host,
                # What gettempdir() answers in the container, without probing.
                "tempfile.tempdir = '/tmp'",
                "print(runpy.run_path(sys.argv[1])['DEFAULT_LOG_PATH'])",
            ]),
            str(FAKE_CARGO),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    assert result.stdout.strip() == FAKE_CARGO_LOG_PATH, (
        "the fake Cargo must log where the verify plays read"
    )


def _decoder_argv(log_path: str) -> list[str]:
    """Return the whole command with which a verify play reads the log."""
    script = (
        f"import json, pathlib; path = pathlib.Path('{log_path}'); "
        "print(json.dumps([json.loads(line) "
        "for line in path.read_text().splitlines() if line]))"
    )
    return ["/usr/bin/python3", "-c", script]


def _module_of(path: Path, task_name: str, module: str) -> dict[str, object]:
    """Return the module arguments of a play's named task."""
    return task_module(find_yaml_task(play_tasks(path), task_name), module)


def test_prepare_removes_the_log_at_the_shared_path() -> None:
    """A log left by an earlier run must not be read as this one's."""
    removal = _module_of(
        PREPARE, "Remove the previous fake Cargo command log", "ansible.builtin.file"
    )

    assert removal == {"path": FAKE_CARGO_LOG_PATH, "state": "absent"}, (
        "prepare.yml must remove the previous log at the shared path"
    )


def test_verify_reads_the_log_at_the_shared_path() -> None:
    """The play variable and the command that uses it are both checked."""
    # The first play holds both the variable and the task that reads the log.
    play = load_yaml_tasks(VERIFY)[0]
    variables = typ.cast("dict[str, object]", play["vars"])
    decoder = _module_of(
        VERIFY,
        "Decode fake Cargo installation commands as JSON Lines",
        "ansible.builtin.command",
    )

    assert variables["mcp_cli_fake_cargo_log"] == FAKE_CARGO_LOG_PATH, (
        "verify.yml must name the path the fixture logs to"
    )
    assert decoder["argv"] == _decoder_argv("{{ mcp_cli_fake_cargo_log }}"), (
        "verify.yml must read the path it names"
    )


def test_verify_weave_reads_the_log_at_the_shared_path() -> None:
    """The existence check and the command that reads the log are both checked."""
    stat = _module_of(
        VERIFY_WEAVE,
        "Check the Weave fixture installation log exists",
        "ansible.builtin.stat",
    )
    decoder = _module_of(
        VERIFY_WEAVE,
        "Decode the Weave fixture installation log as JSON Lines",
        "ansible.builtin.command",
    )

    assert stat == {"path": FAKE_CARGO_LOG_PATH}, (
        "verify-weave.yml must look for the log at the shared path"
    )
    assert decoder["argv"] == _decoder_argv(FAKE_CARGO_LOG_PATH), (
        "verify-weave.yml must read the path the fixture logs to"
    )


def test_verify_weave_matches_decoded_argv_per_crate() -> None:
    """Each crate must be matched on its decoded argument vector."""
    task = find_yaml_task(
        play_tasks(VERIFY_WEAVE),
        "Assert each Weave crate was repaired exactly once",
    )
    assert task["loop"] == ["weave-cli", "weave-driver"], (
        "the repair assertion must cover both Weave crates"
    )
    assert "selectattr('argv', 'equalto'" in _assertion_text(
        VERIFY_WEAVE, "Assert each Weave crate was repaired exactly once"
    ), "each crate must be matched on its decoded argument vector"
    variables = typ.cast("dict[str, object]", task["vars"])
    expected = typ.cast("list[str]", variables["mcp_cli_weave_expected_argv"])
    assert isinstance(expected, list), "the expectation must be an argument vector"
    assert expected[0] == "install", "the expectation must start with the subcommand"
    assert WEAVE_GIT_URL in expected, "the expectation must name the Weave Git source"
    assert expected[-1] == "{{ item }}", (
        "the crate name must be the final argument so the loop targets each crate"
    )
    literal_arguments = [
        argument for argument in expected if not argument.startswith("{{")
    ]
    assert all(" " not in argument for argument in literal_arguments), (
        "every literal Cargo argument must be a separate list element"
    )


def test_verify_weave_rejects_extra_weave_installations() -> None:
    """Duplicate or malformed repairs must fail the scenario."""
    that = _assertion_text(
        VERIFY_WEAVE, "Assert the log holds exactly two Weave repair invocations"
    )
    assert "selectattr('argv', 'contains'" in that, (
        "the duplicate check must match the decoded argument vector"
    )
    assert "== 2" in that, "the scenario must expect exactly two Weave installs"


def test_verify_weave_never_counts_joined_lines() -> None:
    """Counting joined lines hid the repair and reported a false failure."""
    text = VERIFY_WEAVE.read_text(encoding="utf-8")
    assert "splitlines().count(" not in text, (
        "tagged templated strings make list.count() report false negatives"
    )


def test_verify_matches_decoded_cargo_argv_for_the_mcp_cli() -> None:
    """The scenario verifier must read the same structured log contract."""
    task = find_yaml_task(play_tasks(VERIFY), MCP_INSTALL_TASK)
    variables = typ.cast("dict[str, object]", task["vars"])
    expected = typ.cast("list[str]", variables["mcp_cli_expected_mcp_install_argv"])
    expected_mcp_install_argv = [
        "install",
        "--git",
        MCP_GIT_URL,
        "--tag",
        "v0.6.2",
        "--locked",
        "--force",
        "mcp",
    ]
    assert expected == expected_mcp_install_argv, (
        "the mcp CLI must be installed from its pinned tag with no joined string"
    )
    that = _assertion_text(VERIFY, MCP_INSTALL_TASK)
    required_fragments = (
        "selectattr('argv', 'equalto'",
        "selectattr('argv', 'equalto', ['install', '--list'])",
        "| list | length > 0",
    )
    missing = [fragment for fragment in required_fragments if fragment not in that]
    assert not missing, (
        "the verifier must match decoded argv and treat the per-crate listing "
        f"call as a presence check; missing {missing}"
    )


def test_verify_requires_one_legacy_removal_across_converge_and_idempotence() -> None:
    """The scenario must detect a repeated migration during idempotence.

    Verification matches the legacy uninstall argument vector and requires
    exactly one entry, which proves first converge removed it and idempotence
    did not repeat the task.
    """
    that = _assertion_text(VERIFY, LEGACY_REMOVAL_TASK)
    assert "['uninstall', '--package', 'agent-browser']" in that, (
        "verification must identify only the migration's exact uninstall argv"
    )
    assert "| list | length == 1" in that, (
        "the idempotence guard must allow one first-converge removal only"
    )


def test_verify_never_regexes_joined_cargo_lines() -> None:
    """Plain-text matching on the log cannot survive the JSON Lines change."""
    text = VERIFY.read_text(encoding="utf-8")
    assert "search('(?m)^install" not in text, (
        "the verifier must not match joined command strings"
    )
