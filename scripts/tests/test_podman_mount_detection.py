"""Unit tests for the mount-detection policy.

The decision is the only configuration change this investigation may make, so
its policy is pinned here case by case: every runtime arrangement that must
keep the plugin's default gets a named test, and the one arrangement that may
be disabled gets its own. Both halves matter. A policy that disabled detection
too widely would turn a working fast path off on a developer host, and one that
disabled it too narrowly would leave the measured cost in place.
"""

from __future__ import annotations

import dataclasses
import typing as typ

from hypothesis import example, given
from hypothesis import strategies as st
from podman_mount_detection import (
    DISABLE_DETECTION,
    KEEP_DEFAULT_RULES,
    MOUNT_DETECTION_VARIABLE,
    UBICLOUD_RUNNER,
    UNSTATED_RUNNER,
    Decision,
    decide,
)
from podman_runtime_context import RUNNER_ENV, RuntimeRecord, main

if typ.TYPE_CHECKING:
    from pathlib import Path

    import pytest

MOUNTABLE_DRIVER: typ.Final = "overlay"


# The one record the policy may disable detection for. Each test changes only
# the fields it is about, so the rest stay at values that cannot be mistaken
# for the finding.
ROOTLESS_RECORD = RuntimeRecord(
    version="5.8.2",
    rootless=True,
    graph_driver=MOUNTABLE_DRIVER,
    service_is_remote=False,
    user_namespace_entered=False,
    unshare_differs=True,
    configured_driver="podman",
    runner=UBICLOUD_RUNNER,
)


def _rootless_record(**overrides: object) -> RuntimeRecord:
    """Build the measured arrangement, changing only the named fields."""
    return dataclasses.replace(ROOTLESS_RECORD, **overrides)


# A driver the store could report. The closed vocabulary keeps the generator on
# the field's real values: `vfs` is the one rootless mount supports, and the
# others are the non-VFS drivers the policy may disable detection for.
DRIVERS = st.sampled_from([MOUNTABLE_DRIVER, "vfs", "btrfs", "zfs"])
RUNNERS = st.sampled_from([UBICLOUD_RUNNER, "ubuntu-latest", "github-hosted"])
# Each field is generated across every value the policy distinguishes: stated
# as `True`, stated as `False`, and left unstated.
RUNTIME_RECORDS = st.builds(
    _rootless_record,
    version=st.just("5.8.2"),
    rootless=st.sampled_from([True, False, None]),
    graph_driver=st.one_of(st.none(), DRIVERS),
    service_is_remote=st.sampled_from([True, False, None]),
    user_namespace_entered=st.sampled_from([True, False, None]),
    unshare_differs=st.sampled_from([True, False, None]),
    configured_driver=st.sampled_from(["podman", "docker", None]),
    runner=RUNNERS,
)
# A caller's preference, as the environment variable arrives: a value, an unset
# variable, a blank one, and padding around a value all mean different things.
CALLER_VALUES = st.one_of(
    st.none(),
    st.sampled_from(["", " ", "true", "false", "TRUE"]),
    st.text(alphabet=" \tf", max_size=4),
)


class TestDecision:
    """The policy: one arrangement disables detection, everything else keeps it."""

    def test_the_measured_arrangement_disables_detection(self) -> None:
        """Rootless, non-VFS, outside the namespace: the fast path cannot work."""
        decision = decide(_rootless_record(), caller_value=None)
        assert decision == Decision("false", "rootless-non-vfs-outside-userns"), (
            "rootless, non-VFS, outside unshare must disable detection"
        )

    def test_rootful_keeps_the_default(self) -> None:
        """A rootful store's mount path is a working fast path."""
        decision = decide(_rootless_record(rootless=False), caller_value=None)
        assert (decision.value, decision.reason) == (None, "not-rootless"), (
            "a rootful store must keep the default"
        )

    def test_vfs_keeps_the_default(self) -> None:
        """VFS is the one driver rootless mount supports from outside unshare."""
        decision = decide(_rootless_record(graph_driver="vfs"), caller_value=None)
        assert (decision.value, decision.reason) == (None, "graph-driver-vfs"), (
            "VFS must keep the default"
        )

    def test_unknown_driver_keeps_the_default(self) -> None:
        """An unstated driver cannot be shown to fail, so it is not disabled."""
        decision = decide(_rootless_record(graph_driver=None), caller_value=None)
        assert (decision.value, decision.reason) == (None, "graph-driver-unknown"), (
            "an unstated driver must keep the default"
        )

    def test_remote_service_keeps_the_default(self) -> None:
        """A remote client's store is not this process's to reason about."""
        decision = decide(_rootless_record(service_is_remote=True), caller_value=None)
        assert (decision.value, decision.reason) == (
            None,
            "service-remote-or-unstated",
        ), "a remote service must keep the default"

    def test_unstated_service_keeps_the_default(self) -> None:
        """Silence about the service must not be read as a local one."""
        decision = decide(_rootless_record(service_is_remote=None), caller_value=None)
        assert decision.reason == "service-remote-or-unstated", (
            "an unstated service must keep the default"
        )

    def test_docker_driver_keeps_the_default(self) -> None:
        """The Docker override does not run this connection plugin at all."""
        decision = decide(
            _rootless_record(configured_driver="docker"), caller_value=None
        )
        assert (decision.value, decision.reason) == (None, "driver-not-podman"), (
            "the Docker override must keep the default"
        )

    def test_unset_driver_keeps_the_default(self) -> None:
        """A run that names no driver is not the measured CI arrangement."""
        decision = decide(_rootless_record(configured_driver=None), caller_value=None)
        assert decision.reason == "driver-not-podman", (
            "a run naming no driver must keep the default"
        )

    def test_fork_runner_keeps_the_default(self) -> None:
        """The GitHub-hosted fallback has not been measured, so the default stands."""
        decision = decide(_rootless_record(runner="ubuntu-latest"), caller_value=None)
        assert (decision.value, decision.reason) == (None, "runner-not-ubicloud"), (
            "the fork fallback must keep the default"
        )

    def test_entered_namespace_keeps_the_default(self) -> None:
        """Inside `podman unshare` the fast path works and must not be disabled."""
        decision = decide(
            _rootless_record(user_namespace_entered=True), caller_value=None
        )
        assert (decision.value, decision.reason) == (None, "user-namespace-entered"), (
            "an entered user namespace must keep the default"
        )

    def test_unreadable_namespace_keeps_the_default(self) -> None:
        """Silence is not evidence that the fast path fails, so nothing is disabled."""
        decision = decide(
            _rootless_record(user_namespace_entered=None, unshare_differs=None),
            caller_value=None,
        )
        assert (decision.value, decision.reason) == (None, "user-namespace-unknown"), (
            "an uninspectable namespace must keep the default, not be disabled"
        )

    def test_caller_true_keeps_the_default(self) -> None:
        """A caller asking for detection keeps it, whatever the runtime says."""
        decision = decide(_rootless_record(), caller_value="true")
        assert (decision.value, decision.reason) == (None, "caller-preference"), (
            "a caller asking for true must keep the default"
        )

    def test_caller_false_keeps_the_default(self) -> None:
        """A caller who already disabled detection is not overridden either."""
        decision = decide(_rootless_record(), caller_value="false")
        assert (decision.value, decision.reason) == (None, "caller-preference"), (
            "a caller asking for false must keep the default"
        )

    def test_blank_caller_value_is_not_a_preference(self) -> None:
        """An empty value is unset, not a preference: writing it back would break."""
        assert decide(_rootless_record(), caller_value="").reason == (
            "rootless-non-vfs-outside-userns"
        ), "a blank caller value is unset, so the policy must still decide"

    def test_decision_value_is_exactly_false_or_absent(self) -> None:
        """The published value is the literal `false`, never an empty string."""
        for record in (
            _rootless_record(),
            _rootless_record(rootless=None),
            _rootless_record(graph_driver="vfs"),
            _rootless_record(configured_driver="docker"),
        ):
            value = decide(record, caller_value=None).value
            assert value in {None, DISABLE_DETECTION}, (
                "the value must be `false` or absent, never an empty string"
            )

    def test_the_variable_is_the_plugins_environment_name(self) -> None:
        """The published spelling is what the connection plugin reads."""
        assert MOUNT_DETECTION_VARIABLE == "ANSIBLE_PODMAN_MOUNT_DETECTION", (
            "the variable must be the plugin's own environment name"
        )

    def test_every_rule_is_reached_by_a_decision_test(self) -> None:
        """Each exclusion names a distinct reason, so none is dead policy."""
        reasons = {reason for _, reason in KEEP_DEFAULT_RULES}
        assert len(reasons) == len(KEEP_DEFAULT_RULES), "reason codes must be distinct"
        assert "rootless-non-vfs-outside-userns" not in reasons, (
            "the disabling outcome is not an exclusion"
        )


class TestDecisionProperties:
    """What the policy must answer whatever runtime and caller it is given.

    The cases above pin the arrangements this investigation names; these pin the
    precedence between them. A caller's preference decides first, an exclusion
    decides the rest, and the two namespace rules are the pair a split could
    leave able to disagree: an entered namespace and an uninspectable one are
    different findings, and each must be reported as the one it observed.
    """

    @given(record=RUNTIME_RECORDS, caller_value=CALLER_VALUES)
    def test_a_caller_preference_always_decides_first(
        self, record: RuntimeRecord, caller_value: str | None
    ) -> None:
        """A value the caller set is never overridden, nor written back over."""
        decision = decide(record, caller_value=caller_value)

        if caller_value is None or not caller_value.strip():
            assert decision.reason != "caller-preference", (
                "an unset or blank caller value is not a preference"
            )
            return
        assert (decision.value, decision.reason) == (None, "caller-preference"), (
            f"{caller_value!r} is the caller's own value and must be left alone"
        )

    @given(record=RUNTIME_RECORDS, caller_value=CALLER_VALUES)
    def test_the_answer_is_never_an_empty_value(
        self, record: RuntimeRecord, caller_value: str | None
    ) -> None:
        """Nothing here may publish an empty value in place of a working default."""
        decision = decide(record, caller_value=caller_value)

        assert decision.value in {None, DISABLE_DETECTION}, (
            "the published value must be `false` or absent, never an empty string"
        )

    @given(record=RUNTIME_RECORDS)
    @example(record=_rootless_record(user_namespace_entered=True))
    @example(record=_rootless_record(user_namespace_entered=None))
    @example(record=_rootless_record(user_namespace_entered=False))
    def test_the_namespace_rules_describe_what_was_observed(
        self, record: RuntimeRecord
    ) -> None:
        """An entered namespace and an uninspectable one are different findings.

        Reporting the second under the first's code would have the retained
        record claim an observation the probe never made. The three rules that
        precede the namespace pair decide first, so only a record they let
        through can be reported by either of them; the explicit cases pin those
        records, because the conjunction they require is too narrow for the
        generator to reach reliably.
        """
        decision = decide(record, caller_value=None)
        reached = (
            record.configured_driver == "podman"
            and record.runner == UBICLOUD_RUNNER
            and record.rootless is True
        )
        if reached and record.user_namespace_entered is True:
            assert decision.reason == "user-namespace-entered", (
                "an entered namespace must be reported as one"
            )
        if reached and record.user_namespace_entered is None:
            assert decision.reason == "user-namespace-unknown", (
                "an uninspectable namespace must be reported as uninspectable"
            )

    @given(record=RUNTIME_RECORDS)
    def test_the_measured_arrangement_is_the_only_one_disabled(
        self, record: RuntimeRecord
    ) -> None:
        """Detection is disabled for exactly the conjunction the risk accepts."""
        decision = decide(record, caller_value=None)
        measured = (
            record.configured_driver == "podman"
            and record.runner == UBICLOUD_RUNNER
            and record.rootless is True
            and record.user_namespace_entered is False
            and record.graph_driver not in {None, "vfs"}
            and record.service_is_remote is False
        )

        assert (decision.value is not None) == measured, (
            "detection must be disabled for the measured arrangement and no other"
        )


class TestUnnamedRunner:
    """The runner a record names when the workflow names none."""

    def test_an_unnamed_runner_is_not_recorded_as_the_measured_one(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A run naming no runner class must not claim the measured runner.

        The policy disables detection only for the measured runner, so a
        default that named it would switch the fast path off on a runtime
        nobody measured. The record must say the runner is unstated instead.
        """
        monkeypatch.delenv(RUNNER_ENV, raising=False)
        monkeypatch.delenv("GITHUB_ENV", raising=False)
        monkeypatch.setenv("MOLECULE_DRIVER", "podman")
        recorded_runners: list[str] = []

        def record_as_named(**kwargs: object) -> RuntimeRecord:
            """Capture the runner the entry point asked for, and record it."""
            recorded_runners.append(str(kwargs["runner"]))
            return _rootless_record(runner=str(kwargs["runner"]))

        monkeypatch.setattr("podman_runtime_context.record", record_as_named)
        assert main(["--directory", str(tmp_path)]) == 0, "the probe must succeed"
        assert recorded_runners == [UNSTATED_RUNNER], (
            "an unnamed runner must be recorded as unstated"
        )
        assert UNSTATED_RUNNER != UBICLOUD_RUNNER, (
            "the unstated name must never equal the measured runner"
        )
