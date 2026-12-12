"""Verify the contracts of the ``rust_crates`` Rocky 10 Molecule scenario.

These tests connect the scenario configuration, verification playbook, fake
Cargo executable, and aggregate Podman target. They provide fast structural
coverage around the container-backed test so changes cannot silently omit a
Weave source state or stop exercising the scenario through ``make
test-podman``.
"""

import json
import os
import shlex
import subprocess
import sys
import typing as typ
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml
from coderabbit_cli_test_utils import MAKEFILE, REPO_ROOT, extract_make_target
from hypothesis import given, settings
from hypothesis import strategies as st
from jinja2 import Environment
from molecule_makefile_test_utils import MOLECULE_SCENARIO_TARGETS
from rust_crates_scenario import FAKE_CARGO, SCENARIO_DIR
from weave_pin import WEAVE_PIN

RUST_CRATES_SCENARIO_TARGET = "molecule-scenario-rust-crates-rocky10"

CORRECT_WEAVE_CLI_LINE = (
    "weave-cli v0.7.1 (https://github.com/Ataraxy-Labs/weave.git?tag=v0.7.1#abc1234):"
)


def _load_yaml(name: str) -> object:
    """Load one rust_crates Molecule YAML document."""
    return yaml.safe_load((SCENARIO_DIR / name).read_text(encoding="utf-8"))


def _task_named(tasks: list[dict[str, object]], name: str) -> dict[str, object]:
    """Return the scenario task with *name*."""
    return next(task for task in tasks if task.get("name") == name)


def _run_fake_cargo(
    tmp_path: Path,
    installed_lines: list[str],
    cargo_argv: list[str],
) -> tuple[list[str], list[dict[str, list[str]]]]:
    """Run one fake install and return the resulting packages and command log."""
    state_path = tmp_path / "state.json"
    log_path = tmp_path / "commands.jsonl"
    log_path.unlink(missing_ok=True)
    state_path.write_text(
        json.dumps({"installed_lines": installed_lines}),
        encoding="utf-8",
    )
    env = os.environ | {
        "CARGO_FAKE_STATE": str(state_path),
        "CARGO_FAKE_LOG": str(log_path),
        "CARGO_FAKE_WEAVE": str(SCENARIO_DIR / "files/fake-weave.py"),
    }

    subprocess.run(
        [sys.executable, str(FAKE_CARGO), *cargo_argv],
        check=True,
        env=env,
        timeout=30,
    )
    listed = subprocess.run(
        [sys.executable, str(FAKE_CARGO), "install", "--list"],
        check=True,
        capture_output=True,
        env=env,
        text=True,
        timeout=30,
    )
    commands = [
        typ.cast("dict[str, list[str]]", json.loads(line))
        for line in log_path.read_text(encoding="utf-8").splitlines()
    ]
    return listed.stdout.splitlines(), commands


def test_molecule_scenario_exercises_each_weave_source_state() -> None:
    """The scenario must provision absent, correct, and wrong-source hosts."""
    config = typ.cast("dict[str, object]", _load_yaml("molecule.yml"))
    platforms = typ.cast("list[dict[str, object]]", config["platforms"])

    assert len(platforms) == 3, "expected one platform for each Weave source state"
    assert {typ.cast("list[str]", platform["groups"])[0] for platform in platforms} == {
        "weave_absent",
        "weave_correct",
        "weave_wrong_source",
    }, "expected absent, correct-source, and wrong-source platform groups"
    assert all(
        platform["image"] == "quay.io/rockylinux/rockylinux:10"
        for platform in platforms
    ), "all rust_crates scenario platforms must use the Rocky Linux 10 image"
    scenario = typ.cast("dict[str, list[str]]", config["scenario"])
    assert "idempotence" in scenario["test_sequence"], (
        "the rust_crates scenario must exercise a second unchanged converge"
    )


def _role_install_argv() -> list[str]:
    """Return the Weave install argv the role runs, as the fixture sees it.

    Deriving this from ``tasks/weave.yml`` rather than restating it keeps the
    scenario tied to the role. A pinned version or a new Cargo flag changes
    both sides at once instead of leaving the fixture quietly asserting an
    argv the role stopped using.
    """
    tasks = typ.cast(
        "list[dict[str, object]]",
        yaml.safe_load(
            (
                REPO_ROOT
                / "ansible/ansible_collections/df12/workstation/roles/rust_crates/tasks/weave.yml"
            ).read_text(encoding="utf-8")
        ),
    )
    install = next(
        task for task in tasks if str(task.get("name", "")).startswith("Install pinned")
    )
    command = typ.cast("dict[str, list[str]]", install["ansible.builtin.command"])
    # Drop the cargo executable and the looped crate, and resolve the home
    # path to the scenario's root account.
    argv = command["argv"][1:-1]
    return [
        item.replace("{{ ansible_env.HOME }}", "/root").replace(
            "{{ rust_crates_weave_version }}", WEAVE_PIN
        )
        for item in argv
    ]


def test_verify_asserts_forced_installs_and_correct_source_skip() -> None:
    """Verification must distinguish install, forced replacement, and skip."""
    plays = typ.cast("list[dict[str, object]]", _load_yaml("verify.yml"))
    verify_play = plays[0]
    variables = typ.cast("dict[str, object]", verify_play["vars"])
    tasks = typ.cast("list[dict[str, object]]", verify_play["tasks"])

    expected_count = str(variables["rust_crates_expected_install_count"])
    template = Environment(autoescape=True).from_string(expected_count)
    for group, expected in [
        ("weave_absent", 2),
        ("weave_correct", 0),
        ("weave_wrong_source", 2),
    ]:
        assert int(template.render(group_names=[group])) == expected, (
            f"{group} must expect {expected} install invocations"
        )
    assert variables["rust_crates_expected_install_argv"] == _role_install_argv(), (
        "verification must require the install argv the role actually runs"
    )

    count_assertion = typ.cast(
        "dict[str, list[str]]",
        _task_named(
            tasks,
            "Assert Weave install count distinguishes skip from forced replacement",
        )["ansible.builtin.assert"],
    )
    assert count_assertion["that"] == [
        "rust_crates_weave_install_commands | length == rust_crates_expected_install_count | int"
    ], "verification must compare Weave installs with the host-state count"

    removal_assertion = typ.cast(
        "dict[str, list[str]]",
        _task_named(tasks, "Assert legacy Cargo agent-browser was removed")[
            "ansible.builtin.assert"
        ],
    )
    assert removal_assertion["that"] == [
        "rust_crates_agent_browser_uninstalls | length == 1"
    ], "verification must require exactly one legacy agent-browser removal"

    install_assertion = typ.cast(
        "dict[str, list[str]]",
        _task_named(tasks, "Assert each Weave install is locked and forced")[
            "ansible.builtin.assert"
        ],
    )
    assert (
        "item.argv[:-1] == rust_crates_expected_install_argv"
        in install_assertion["that"]
    ), "each recorded install must use the required forced upstream command"
    assert (
        "item.argv[-1] in ['weave-cli', 'weave-driver']" in install_assertion["that"]
    ), "recorded installs must cover only weave-cli and weave-driver"

    source_assertion = typ.cast(
        "dict[str, list[str]]",
        _task_named(tasks, "Assert both crates have the correct tagged source")[
            "ansible.builtin.assert"
        ],
    )
    source_conditions = "\n".join(source_assertion["that"])
    required_source_fragments = ("weave-cli", "weave-driver", "agent-browser")
    missing_source_fragments = tuple(
        fragment
        for fragment in required_source_fragments
        if fragment not in source_conditions
    )
    assert not missing_source_fragments, (
        "final package verification must retain both tagged Weave crates and "
        "exclude the legacy Cargo agent-browser; "
        f"missing={missing_source_fragments!r}"
    )


def test_make_molecule_schedules_the_rust_crates_scenario() -> None:
    """The Podman gate must schedule rust_crates through its own target.

    The aggregate ``molecule`` target dispatches to the per-scenario targets
    named in ``MOLECULE_SCENARIO_TARGETS``, so registration there is what
    actually gets the scenario run. Importing that list from the shared
    helper keeps this check on the same source as the scheduler contracts.
    """
    assert RUST_CRATES_SCENARIO_TARGET in MOLECULE_SCENARIO_TARGETS, (
        "the scenario must be registered for the scheduler to run it"
    )

    recipe = extract_make_target(
        MAKEFILE.read_text(encoding="utf-8"), RUST_CRATES_SCENARIO_TARGET
    )
    tokens = shlex.split(recipe.replace("\\\n", " "), comments=True)

    assert tokens[:3] == [
        "cd",
        "ansible/ansible_collections/df12/workstation/roles/rust_crates",
        "&&",
    ], "the recipe must enter the role"
    assert "MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX)" in tokens[3:-6], (
        "the recipe must export the instance suffix"
    )
    assert all("=" in token for token in tokens[3:-6]), (
        "only environment assignments may precede Molecule"
    )
    assert tokens[-6:] == [
        "$(MOLECULE)",
        "test",
        "-s",
        "rocky10",
        "-d",
        "$(MOLECULE_DRIVER)",
    ], "the recipe must execute Molecule, not echo or comment its command"


def test_fake_cargo_records_forced_install_and_updates_source(tmp_path: Path) -> None:
    """A forced git install must be logged and become visible to --list."""
    cargo_argv = [
        "install",
        "--git",
        "https://github.com/Ataraxy-Labs/weave.git",
        "--tag",
        "v0.7.1",
        "--locked",
        "--force",
        "--root",
        str(tmp_path / "cargo"),
        "weave-cli",
    ]
    unrelated_line = "cargo-nextest v0.9.99:"
    listed_lines, commands = _run_fake_cargo(
        tmp_path,
        [
            unrelated_line,
            "weave-cli v0.7.1 (https://github.com/Other/weave.git?tag=v0.7.1#bad1234):",
            "weave-cli v0.7.1:",
        ],
        cargo_argv,
    )

    assert commands == [{"argv": cargo_argv}], (
        "the fixture must record the exact forced install invocation once"
    )
    assert listed_lines == [unrelated_line, CORRECT_WEAVE_CLI_LINE], (
        "forced installation must preserve unrelated crates and replace all stale "
        "entries with one correct source"
    )


def test_fake_cargo_listing_is_read_only_for_correct_source(tmp_path: Path) -> None:
    """Repeated package queries leave correct-source state and the log unchanged."""
    state_path = tmp_path / "state.json"
    log_path = tmp_path / "commands.jsonl"
    state_path.write_text(
        json.dumps({"installed_lines": [CORRECT_WEAVE_CLI_LINE]}),
        encoding="utf-8",
    )
    env = os.environ | {
        "CARGO_FAKE_STATE": str(state_path),
        "CARGO_FAKE_LOG": str(log_path),
    }

    outputs = [
        subprocess.run(
            [sys.executable, str(FAKE_CARGO), "install", "--list"],
            check=True,
            capture_output=True,
            env=env,
            text=True,
            timeout=30,
        ).stdout.splitlines()
        for _ in range(2)
    ]

    assert outputs == [[CORRECT_WEAVE_CLI_LINE], [CORRECT_WEAVE_CLI_LINE]], (
        "repeated guard queries must return the exact correct-source state"
    )
    assert not log_path.exists(), (
        "read-only guard queries must not be recorded as install invocations"
    )


def test_fake_cargo_removes_legacy_agent_browser_and_preserves_other_crates(
    tmp_path: Path,
) -> None:
    """A legacy removal must update only agent-browser fixture state."""
    cargo_argv = ["uninstall", "--package", "agent-browser"]
    unrelated_line = "cargo-nextest v0.9.99:"
    listed_lines, commands = _run_fake_cargo(
        tmp_path,
        [unrelated_line, "agent-browser v0.0.0:"],
        cargo_argv,
    )

    assert commands == [{"argv": cargo_argv}], (
        "the fixture must record the exact legacy removal invocation once"
    )
    assert listed_lines == [unrelated_line], (
        "legacy removal must preserve unrelated Cargo packages"
    )


# Process startup depends on shared-host load; each subprocess has its own timeout.
@settings(deadline=None, max_examples=25)
@given(
    unrelated_lines=st.lists(
        st.sampled_from([
            "cargo-nextest v0.9.99:",
            "cross v0.2.5:",
            "eza v0.20.0:",
            "hyperfine v1.19.0:",
        ]),
        unique=True,
    ),
    stale_sources=st.lists(
        st.sampled_from([
            "weave-cli v0.7.1:",
            "weave-cli v0.7.1 (registry+https://github.com/rust-lang/crates.io-index):",
            "weave-cli v0.7.1 (https://github.com/Other/weave.git?tag=v0.7.1#bad1234):",
            "weave-cli v0.7.1 (https://github.com/Ataraxy-Labs/weave.git?rev=bad1234#bad1234):",
        ]),
        min_size=1,
        unique=True,
    ),
)
def test_fake_cargo_install_preserves_unrelated_packages_and_replaces_stale_sources(
    unrelated_lines: list[str],
    stale_sources: list[str],
) -> None:
    """A fake install preserves other crates and canonicalizes its target."""
    with TemporaryDirectory() as temporary_directory:
        cargo_argv = [
            "install",
            "--git",
            "https://github.com/Ataraxy-Labs/weave.git",
            "--tag",
            "v0.7.1",
            "--locked",
            "--force",
            "--root",
            str(Path(temporary_directory) / "cargo"),
            "weave-cli",
        ]
        listed_lines, commands = _run_fake_cargo(
            Path(temporary_directory),
            [*unrelated_lines, *stale_sources],
            cargo_argv,
        )

    assert listed_lines == [*unrelated_lines, CORRECT_WEAVE_CLI_LINE], (
        "every stale target entry must become one canonical source entry"
    )
    assert commands == [{"argv": cargo_argv}], (
        "each generated transition must record exactly one forced install"
    )
