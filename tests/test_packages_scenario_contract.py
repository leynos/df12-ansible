"""Structural contracts for the packages Molecule scenario verification.

The production install list is covered by ``test_packages_role.py``. This
module owns the verify play: how it observes the installed RPMs, which
commands it may run, and what its imported assertion file may read. The
prepare play's RPM Python binding contracts live in
``test_packages_prepare_contract.py``, and the behavioural counterpart, which
runs the real assertion file, lives in
``test_packages_requested_rpm_verification_behaviour.py``. The play contracts
are split across modules so each stays under the linted file-length ceiling.
"""

from __future__ import annotations

from pathlib import Path

from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    iter_yaml_tasks,
    leaf_strings,
    load_yaml_tasks,
    play_tasks,
    task_module,
)
from yaml_task_modules import iter_task_modules

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGES_SCENARIO = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/packages/molecule/rocky10"
)
PACKAGES_VERIFY = PACKAGES_SCENARIO / "verify.yml"
PACKAGES_ASSERTIONS = PACKAGES_SCENARIO / "requested_rpm_assertions.yml"

OBSERVATION_TASK = "Observe the installed RPM packages"
IMPORT_TASK = "Verify the requested DNF tools"
OBSERVATION_RESULT = "packages_requested_dnf_tool_facts"
RPMINSPECT_STAT_TASK = "Stat the rpminspect generic configuration"
RPPMINSPECT_ASSERT_TASK = "Assert rpminspect has a usable configuration"
BWRAP_PROBE_TASK = "Run bwrap --version"
BWRAP_ASSERT_TASK = "Assert bwrap is executable at /usr/bin/bwrap"
BWRAP_RESULT = "packages_bwrap_version"
FFMPEG_ENCODERS_TASK = "List the FFmpeg encoders"
FFMPEG_DECODERS_TASK = "List the FFmpeg decoders"
FFPROBE_VERSION_TASK = "Query the ffprobe version"
FFMPEG_ASSERT_TASK = "Assert FFmpeg and ffprobe provide the real-media fixture codecs"

# Every command the verify play runs is a named, read-only probe whose output
# an assertion consumes. Adding another command task means extending this
# tuple and the test that pins each task's argv, so a widening command cannot
# slip in unnoticed.
READ_ONLY_COMMAND_PROBES = (
    BWRAP_PROBE_TASK,
    FFMPEG_ENCODERS_TASK,
    FFMPEG_DECODERS_TASK,
    FFPROBE_VERSION_TASK,
)

# Each FFmpeg-family probe: its task name, the argv it must run and the result
# the codec assertion reads.
FFMPEG_PROBES = (
    (
        FFMPEG_ENCODERS_TASK,
        ["/usr/bin/ffmpeg", "-hide_banner", "-encoders"],
        "packages_ffmpeg_encoders",
    ),
    (
        FFMPEG_DECODERS_TASK,
        ["/usr/bin/ffmpeg", "-hide_banner", "-decoders"],
        "packages_ffmpeg_decoders",
    ),
    (
        FFPROBE_VERSION_TASK,
        ["/usr/bin/ffprobe", "-hide_banner", "-version"],
        "packages_ffprobe_version",
    ),
)

# The verify play may observe state and assert on it, and nothing else: it must
# never repair, install or enable anything on the host it reports about.
READ_ONLY_VERIFY_MODULES = {
    "ansible.builtin.package_facts",
    "ansible.builtin.import_tasks",
    "ansible.builtin.stat",
    "ansible.builtin.assert",
    "ansible.builtin.command",
}

LOOP_KEYS = ("loop", "with_items", "with_dict", "with_together", "with_fileglob")

PINNED_ASSERTIONS = (
    "Require a fresh RPM package observation",
    "Require a mapping of installed RPM records",
    "Require non-empty installed records for requested DNF tools",
    "Assert requested DNF tools are installed",
)

# Filters that would rederive the expected vector or second-guess its order.
DISALLOWED_DERIVATION = ("difference", "unique", "symmetric_difference", "regex_")


def verify_tasks() -> list[YamlTask]:
    """Return the verification play's task list."""
    return play_tasks(PACKAGES_VERIFY)


def assertion_tasks() -> list[YamlTask]:
    """Return the imported assertion task list."""
    return load_yaml_tasks(PACKAGES_ASSERTIONS)


def task_text(task: YamlTask) -> str:
    """Return every string in *task* as one searchable document."""
    return "\n".join(leaf_strings(task))


def task_names(tasks: list[YamlTask]) -> list[str]:
    """Return task names in their declared order."""
    return [str(task.get("name")) for task in tasks]


def iterates(task: YamlTask) -> bool:
    """Return whether *task* repeats itself per item."""
    return any(key in task for key in LOOP_KEYS)


class TestPackagesVerifyPlay:
    """Exercise how the verify play observes the installed RPMs."""

    def test_observation_uses_one_batched_rpm_query(self) -> None:
        """One registered RPM fact query replaces a query per expected name."""
        observation = find_yaml_task(verify_tasks(), OBSERVATION_TASK)
        config = task_module(observation, "ansible.builtin.package_facts")

        assert config == {"manager": ["rpm"], "strategy": "first"}, (
            "the observation must select the RPM manager once and stop at the "
            f"first usable manager, got {config!r}"
        )
        assert observation.get("register") == OBSERVATION_RESULT, (
            f"the observation must register its result as {OBSERVATION_RESULT!r}"
        )
        assert observation.get("changed_when") is False, (
            "observing installed packages must not report a change"
        )
        assert observation.get("ignore_errors") is True, (
            "a failed query must stay observable so the assertions can explain it"
        )
        for key in (*LOOP_KEYS, "failed_when", "check_mode"):
            assert key not in observation, (
                f"the observation must not use {key!r}; one query covers every name"
            )

    def test_verify_play_observes_and_asserts_only(self) -> None:
        """The verify play never queries one name, installs, or repairs."""
        tasks = verify_tasks()
        modules = [module for module, _ in iter_task_modules(tasks)]

        assert modules.count("ansible.builtin.package_facts") == 1, (
            "the verify play must make exactly one package_facts observation, "
            f"got {modules.count('ansible.builtin.package_facts')}"
        )
        assert set(modules) == READ_ONLY_VERIFY_MODULES, (
            "the verify play must only observe and assert; unexpected modules: "
            f"{sorted(set(modules) - READ_ONLY_VERIFY_MODULES)}"
        )
        looped = [task.get("name") for task in iter_yaml_tasks(tasks) if iterates(task)]
        assert not looped, f"the verify play must not loop, but {looped} does"
        assert not [
            task.get("name") for task in iter_yaml_tasks(tasks) if "failed_when" in task
        ], "the verify play must assert on a failed observation, not mask it"
        commands = [
            task.get("name")
            for module, task in iter_task_modules(tasks)
            if module == "ansible.builtin.command"
        ]
        assert commands == list(READ_ONLY_COMMAND_PROBES), (
            "the verify play must run only its named read-only probes, got "
            f"{commands!r}"
        )

    def test_verify_play_runs_the_bwrap_executable(self) -> None:
        """``bwrap`` starts, rather than merely being registered as an RPM."""
        tasks = verify_tasks()
        probe = find_yaml_task(tasks, BWRAP_PROBE_TASK)
        command = task_module(probe, "ansible.builtin.command")
        assert command.get("cmd") == "/usr/bin/bwrap --version", (
            "the bwrap probe must invoke the installed absolute path, got "
            f"{command.get('cmd')!r}"
        )
        assert probe.get("changed_when") is False, "the probe must not report change"
        assert probe.get("register") == BWRAP_RESULT, (
            f"the bwrap probe must register as {BWRAP_RESULT!r}"
        )
        names = task_names(tasks)
        assert names.index(BWRAP_PROBE_TASK) < names.index(BWRAP_ASSERT_TASK), (
            "the bwrap probe must run before the assertion that reads it"
        )
        cells = task_module(
            find_yaml_task(tasks, BWRAP_ASSERT_TASK), "ansible.builtin.assert"
        )
        assert cells["that"] == [
            f"{BWRAP_RESULT}.rc == 0",
            f"'bubblewrap' in {BWRAP_RESULT}.stdout",
        ], (
            "the bwrap assertion must require a zero return code and a "
            f"bubblewrap version output, got {cells['that']!r}"
        )
        assert "/usr/bin/bwrap" in str(cells.get("fail_msg")), (
            "the bwrap failure message must name the executable"
        )

    def test_verify_play_runs_the_ffmpeg_executables(self) -> None:
        """``ffmpeg`` and ``ffprobe`` start, not merely being registered RPMs."""
        tasks = verify_tasks()
        names = task_names(tasks)
        for task_name, argv, register in FFMPEG_PROBES:
            probe = find_yaml_task(tasks, task_name)
            command = task_module(probe, "ansible.builtin.command")
            assert command.get("argv") == argv, (
                f"{task_name} must invoke the installed absolute path, got "
                f"{command.get('argv')!r}"
            )
            assert probe.get("changed_when") is False, (
                f"{task_name} must not report a change"
            )
            assert probe.get("register") == register, (
                f"{task_name} must register as {register!r}"
            )
            assert names.index(task_name) < names.index(FFMPEG_ASSERT_TASK), (
                f"{task_name} must run before the codec assertion that reads it"
            )

    def test_verify_play_pins_the_fixture_codec_set(self) -> None:
        """The real-media codecs are pinned without constraining the full build."""
        assertion = find_yaml_task(verify_tasks(), FFMPEG_ASSERT_TASK)
        cells = task_module(assertion, "ansible.builtin.assert")
        assert cells["that"] == [
            "packages_ffmpeg_encoders.rc == 0",
            "packages_ffmpeg_decoders.rc == 0",
            "packages_ffprobe_version.rc == 0",
            "'ffprobe version' in packages_ffprobe_version.stdout",
            "packages_ffmpeg_missing_encoders | length == 0",
            "packages_ffmpeg_missing_decoders | length == 0",
        ], (
            "the codec assertion must require every pinned encoder and the "
            f"mpeg4 decoder, got {cells['that']!r}"
        )
        variables = assertion.get("vars")
        assert isinstance(variables, dict), "the codec assertion must derive values"
        assert variables.get("packages_ffmpeg_fixture_encoders") == [
            "mpeg4",
            "ppm",
            "rawvideo",
        ], "the fixture encoder set must stay mpeg4, ppm and rawvideo"
        assert variables.get("packages_ffmpeg_fixture_decoders") == ["mpeg4"], (
            "the fixture decoder set must stay the mpeg4 decoder BeatCue reads"
        )
        encoder_names = str(variables.get("packages_ffmpeg_encoder_names"))
        decoder_names = str(variables.get("packages_ffmpeg_decoder_names"))
        assert "regex_findall" in encoder_names, (
            "encoder names must be parsed from the listing, not substring-matched"
        )
        assert "regex_findall" in decoder_names, (
            "decoder names must be parsed from the listing, not substring-matched"
        )

    def test_verify_play_imports_assertions_after_the_observation(self) -> None:
        """The assertion file runs on the fresh result and before rpminspect."""
        names = task_names(verify_tasks())

        assert names.index(OBSERVATION_TASK) < names.index(IMPORT_TASK), (
            "the observation must run before the assertions that read it"
        )
        assert names.index(IMPORT_TASK) < names.index(RPMINSPECT_STAT_TASK), (
            "the rpminspect assertion must keep its place after the tool checks"
        )
        imported = task_module(
            find_yaml_task(verify_tasks(), IMPORT_TASK), "ansible.builtin.import_tasks"
        )
        assert imported.get("file") == PACKAGES_ASSERTIONS.name, (
            "the verify play must import the shared assertion file, got "
            f"{imported.get('file')!r}"
        )

    def test_verify_play_retains_the_rpminspect_assertion(self) -> None:
        """The usable rpminspect configuration stays a separate assertion."""
        tasks = verify_tasks()
        stat = task_module(
            find_yaml_task(tasks, RPMINSPECT_STAT_TASK), "ansible.builtin.stat"
        )
        assert stat.get("path") == "/usr/share/rpminspect/generic.yaml", (
            "the rpminspect assertion must inspect the generic configuration"
        )
        assertion = task_module(
            find_yaml_task(tasks, RPPMINSPECT_ASSERT_TASK), "ansible.builtin.assert"
        )
        assert assertion.get("that") == ["packages_rpminspect_config.stat.exists"], (
            "the rpminspect assertion must require the configuration to exist"
        )


class TestRequestedRpmAssertions:
    """Exercise what the shared assertion file may read."""

    def test_assertion_tasks_are_ordered_and_read_only(self) -> None:
        """Each staged assertion has one job and changes nothing."""
        tasks = assertion_tasks()

        assert task_names(tasks) == list(PINNED_ASSERTIONS), (
            "the assertion file must keep its staged task order, got "
            f"{task_names(tasks)}"
        )
        assert [module for module, _ in iter_task_modules(tasks)] == [
            "ansible.builtin.assert"
        ] * len(tasks), "the assertion file must only assert"
        assert not [
            task.get("name")
            for task in tasks
            if {*LOOP_KEYS, "failed_when", "ignore_errors", "check_mode"} & set(task)
        ], "the assertion file must not loop, mask failures or override check mode"
        assert not [
            task.get("name") for task in tasks if "set_fact" in task_text(task)
        ], "assertions must derive values in task vars, not set_fact"

    def test_assertions_read_only_the_registered_observation(self) -> None:
        """Only the registered query result is read, never ambient facts.

        ``ansible_facts.packages`` may already hold a cached copy from an
        earlier gather, so reading it directly would let a skipped or failed
        query pass on stale data.
        """
        offenders = [
            task.get("name")
            for task in assertion_tasks()
            if task_text(task).count("ansible_facts")
            != task_text(task).count(f"{OBSERVATION_RESULT}.ansible_facts")
        ]

        assert not offenders, (
            "these assertions read package facts from somewhere other than "
            f"{OBSERVATION_RESULT!r}: {offenders}"
        )

    def test_assertions_derive_names_without_reordering_filters(self) -> None:
        """Missing names keep vector order, and stay literal until compared."""
        documents = [task_text(task) for task in assertion_tasks()]

        for document in documents:
            matched = [
                filter_name
                for filter_name in DISALLOWED_DERIVATION
                if filter_name in document
            ]
            assert not matched, (
                f"assertions must not rederive the vector with {matched}"
            )

    def test_missing_tool_diagnostic_lists_exact_names(self) -> None:
        """The membership assertion reports every missing name, in order."""
        membership = find_yaml_task(assertion_tasks(), PINNED_ASSERTIONS[-1])
        cells = task_module(membership, "ansible.builtin.assert")
        fail_msg = str(cells.get("fail_msg"))

        assert "Missing requested DNF tools in Rocky 10:" in fail_msg, (
            "the membership failure must name the missing tools"
        )
        assert "packages_requested_dnf_missing | join" in fail_msg, (
            "the diagnostic must list the missing names themselves, not a count"
        )
        assert cells.get("that") == ["packages_requested_dnf_missing | length == 0"], (
            "membership must be decided by the complete missing-name list"
        )
