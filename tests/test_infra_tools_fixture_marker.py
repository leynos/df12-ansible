"""Static contracts for the infrastructure fixture's expected-state marker.

The shared `rocky10` preparation derives its marker from the executables
actually installed, so a repeated `molecule prepare --force` records what is
there rather than resetting the marker to a stale guess. These checks pin that
structure without executing Ansible; the runtime behaviour is exercised by the
Molecule scenarios and by
`tests/test_infra_tools_retained_prepare_behaviour.py`.
"""

import pytest
from infra_tools_fixture_prepare_contract import (
    CHECK_STATE,
    DERIVE_TASK,
    MARKER_TASK,
    OUTDATED_MARKER_TASK,
    OUTDATED_TASK,
    PROBE_TASK,
    REMOVE_TASK,
    RPM_TASK,
    SHARED_PREPARE,
    SPEC_TASK,
    STAT_TASK,
    UPDATE_PREPARE,
    archive_specs,
    creates_guards,
    play_vars,
    shared_tasks,
    task_index,
)
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks, task_module

TOFU_SPEC = "/tmp/infra-tools-tofu.spec"  # ruff: ignore[hardcoded-temp-file] - Disposable container fixture path, not a host temporary file.


@pytest.mark.parametrize(
    ("earlier", "later"),
    [
        (STAT_TASK, PROBE_TASK),
        (PROBE_TASK, DERIVE_TASK),
        (DERIVE_TASK, REMOVE_TASK),
        (REMOVE_TASK, MARKER_TASK),
    ],
)
def test_preparation_orders_its_marker_steps(earlier: str, later: str) -> None:
    """The marker must follow the inspection that decides it."""
    tasks = shared_tasks()
    assert task_index(tasks, earlier) < task_index(tasks, later), (
        f"{earlier!r} must run before {later!r}"
    )


def test_preparation_probes_only_existing_executables() -> None:
    """The version probe must skip an absent path and must not fail the run."""
    tasks = shared_tasks()
    stat = find_yaml_task(tasks, STAT_TASK)
    assert task_module(stat, "ansible.builtin.stat").get("path") == "{{ item.path }}", (
        "the inspection must read each installed tool path"
    )

    probe = find_yaml_task(tasks, PROBE_TASK)
    assert probe.get("when") == "item.stat.exists", (
        "an absent executable must not be executed"
    )
    assert probe.get("changed_when") is False, "a version probe makes no change"
    assert probe.get("failed_when") is False, (
        "a broken installed tool must be reset, not fail preparation"
    )
    argv = task_module(probe, "ansible.builtin.command").get("argv")
    assert isinstance(argv, list), "the probe must use an argument vector"
    assert "--version" in argv, "the probe must read the installed version"


def test_preparation_derives_pinned_only_from_the_exact_pair() -> None:
    """The marker must be derived from both paths, probes, and exact output."""
    derive = find_yaml_task(shared_tasks(), DERIVE_TASK)
    expression = task_module(derive, "ansible.builtin.set_fact").get(
        "infra_tools_fixture_pinned"
    )
    assert isinstance(expression, str), "the derivation must set the pinned fact"
    for fragment in (
        "isreg",
        "executable",
        "probe.rc",
        "probe.stdout",
        "expected_output",
    ):
        assert fragment in expression, (
            f"the derivation must require {fragment!r} for each installed tool"
        )

    expected = play_vars().get("infra_tools_fixture_tools")
    assert isinstance(expected, list), "the preparation must declare its tools"
    outputs = [tool.get("output") for tool in expected if isinstance(tool, dict)]
    assert outputs == [
        "TFLint version {{ infra_tools_tflint_version }}",
        "Conftest: {{ infra_tools_conftest_version }}",
    ], "the derived marker must match the fixture's exact version lines"

    # The dry-run oracle keeps its own copy of the same two version tokens; it
    # must not consume the preparation's derived facts.
    check_source = CHECK_STATE.read_text(encoding="utf-8")
    for token in ("'TFLint version '", "'Conftest: '", "infra_tools_tflint_version"):
        assert token in check_source, (
            f"check_state.yml must keep its independent expectation {token!r}"
        )


def test_preparation_resets_unmatched_tools_before_recording_absent() -> None:
    """A non-pinned pair must be removed, then recorded as the absent state."""
    tasks = shared_tasks()
    remove = find_yaml_task(tasks, REMOVE_TASK)
    assert task_module(remove, "ansible.builtin.file").get("state") == "absent", (
        "an unmatched pair must be removed so absent is truthful"
    )
    assert remove.get("when") == "not infra_tools_fixture_pinned", (
        "only a genuinely pinned pair may keep its executables"
    )

    marker = find_yaml_task(tasks, MARKER_TASK)
    marker_args = task_module(marker, "ansible.builtin.copy")
    assert marker_args.get("mode") == "0644", "the marker must keep its mode"
    content = marker_args.get("content")
    assert isinstance(content, str), "the marker must be templated content"
    assert "'pinned' if infra_tools_fixture_pinned else 'absent'" in content, (
        "the marker must record the derived state in both directions"
    )


def test_check_state_keeps_an_independent_oracle() -> None:
    """The dry-run assertions must read the marker, not the preparation facts."""
    source = CHECK_STATE.read_text(encoding="utf-8")
    assert "/opt/infra-tools-fixture/expected-state" in source, (
        "the dry-run oracle must read the prepared marker file"
    )
    for derived in ("infra_tools_fixture_pinned", "infra_tools_fixture_stale_archives"):
        assert derived not in source, (
            f"the dry-run oracle must stay independent of {derived!r}"
        )


def test_update_scenario_imports_preparation_then_reseeds_the_outdated_seed() -> None:
    """The update scenario must keep its deliberate 0.1.0 seed after the import."""
    plays = load_yaml_tasks(UPDATE_PREPARE)
    assert (
        plays[0].get("ansible.builtin.import_playbook") == "../rocky10/prepare.yml"
    ), "the update scenario must import the shared preparation first"
    tasks = plays[1].get("tasks")
    assert isinstance(tasks, list), "the update scenario must reseed installed tools"

    executables = find_yaml_task(tasks, OUTDATED_TASK)
    loop = executables.get("loop")
    assert isinstance(loop, list), "the outdated seed must name both tools"
    outputs = [entry.get("output") for entry in loop if isinstance(entry, dict)]
    assert outputs == ["TFLint version 0.1.0", "Conftest: 0.1.0"], (
        "the update scenario must keep its deliberate outdated executable outputs"
    )

    marker = find_yaml_task(tasks, OUTDATED_MARKER_TASK)
    content = task_module(marker, "ansible.builtin.copy").get("content")
    assert content == "outdated\n", "the update scenario must record the outdated state"


def test_open_tofu_specification_is_unconditionally_rewritten() -> None:
    """The recreated specification file proves a forced preparation ran."""
    spec = find_yaml_task(shared_tasks(), SPEC_TASK)
    assert "when" not in spec, "the specification task must not be guarded"
    assert "creates" not in spec, "the specification task must not be guarded"
    assert task_module(spec, "ansible.builtin.copy").get("dest") == TOFU_SPEC, (
        "the recreated specification path must stay observable"
    )


def test_preparation_has_no_archive_creates_guards() -> None:
    """An existing archive must not suppress a rebuild of changed content."""
    tasks = shared_tasks()
    guarded = [
        (name, path)
        for name, path in creates_guards(tasks)
        if "archive" in str(name).lower()
    ]
    assert guarded == [], f"archive builds must not use creates: {guarded}"

    assert creates_guards(tasks) == [
        (RPM_TASK, "/root/rpmbuild/RPMS/noarch/tofu-0.0.0-fixture.noarch.rpm")
    ], "only the static OpenTofu RPM build may keep a creates guard"


def test_preparation_declares_both_fixture_sources() -> None:
    """The marker and the archives must share one declaration of the pair."""
    declared = play_vars().get("infra_tools_fixture_tools")
    assert isinstance(declared, list), "the preparation must declare its tools"
    names = [tool.get("name") for tool in declared if isinstance(tool, dict)]
    assert names == ["tflint", "conftest"], (
        "the preparation must derive and write both fixture executables"
    )
    assert [archive.get("name") for archive in archive_specs()] == [
        "tflint.zip",
        "conftest.tar.gz",
    ], "the archives must be declared beside the tools they package"
    assert SHARED_PREPARE.is_file(), "the shared preparation must exist"
