"""Launcher and storage-phase records as the sampler counts them.

Launcher records are self-reported from the owner's session, so the sampler
accepts them only from the owner's UID as journald attributes it. Storage phase
records come from the provisioning run as root. Both become bounded counters
and the latest duration of a fixed phase.

Run with::

    make test
"""

from __future__ import annotations

import pytest
from codegraph_telemetry_support import (
    ENGINE_UNIT,
    LIVENESS_UNIT,
    Dynamic,
    telemetry_entry,
    telemetry_module,
)

lifecycle = telemetry_module("codegraph_sampler", "lifecycle")
launcher_records = telemetry_module("codegraph_sampler", "launcher_records")
launcher_metrics = telemetry_module("codegraph_sampler", "launcher_metrics")
state = telemetry_module("codegraph_sampler", "state")

OWNER = "1500"
TRUST = lifecycle.Trust(ENGINE_UNIT, LIVENESS_UNIT, OWNER)


def _launch(at: float, uid: str = OWNER, **fields: object) -> dict[str, object]:
    """Build a ``launcher_run`` entry sent by ``uid``.

    Returns
    -------
    dict[str, object]
        The entry as journald would store it.
    """
    return telemetry_entry("launcher", "launcher_run", at, _uid=uid, **fields)


def _apply(*entries: dict[str, object]) -> tuple[Dynamic, list[str | None]]:
    """Apply entries to a fresh state.

    Returns
    -------
    tuple[Dynamic, list[str | None]]
        The state and each entry's rejection.
    """
    current = state.State()
    return current, [lifecycle.apply_entry(current, e, TRUST) for e in entries]


def test_a_refused_launch_counts_by_category_and_times_its_phases() -> None:
    """The result, the category and each phase's duration are counted."""
    current, rejected = _apply(
        _launch(
            1.0,
            launch_result="refused",
            launcher_category="socket_unverified",
            workspace_seconds=0.05,
            socket_seconds=2.0,
        )
    )

    assert rejected == [None], "the owner's record is accepted"
    assert current.value("launches", "refused") == 1, "the launch is counted"
    assert current.value("refusals", "socket_unverified") == 1, "by its category"
    assert current.value("phase_count", "socket") == 1, "the phase is counted"
    assert current.value("phase_ms", "socket") == 2000, "its time accumulates in ms"
    assert current.stamps["phase_last.socket"] == pytest.approx(2.0), (
        "the latest duration is kept"
    )


def test_an_attached_launch_is_not_a_refusal() -> None:
    """A successful launch moves the launch counter only."""
    current, _ = _apply(_launch(1.0, launch_result="attached", attach_seconds=0.2))

    assert current.value("launches", "attached") == 1, "attached is counted"
    assert not current.counters.get("refusals"), "no refusal is counted"


def test_only_the_owner_may_speak_for_the_launcher() -> None:
    """A launcher record from another UID, or with no owner configured, is untrusted."""
    _, rejected = _apply(_launch(1.0, uid="0", launch_result="attached"))
    assert rejected == [lifecycle.REJECTED_UNTRUSTED], "another UID is untrusted"

    current = state.State()
    unconfigured = lifecycle.Trust(ENGINE_UNIT, LIVENESS_UNIT)
    outcome = lifecycle.apply_entry(
        current, _launch(2.0, launch_result="attached"), unconfigured
    )
    assert outcome == lifecycle.REJECTED_UNTRUSTED, "no owner UID, no launcher trust"
    assert not current.counters, "an untrusted record moves nothing"


def test_a_disconnect_is_counted() -> None:
    """A lost engine connection after attachment adds to its counter."""
    entry = telemetry_entry("launcher", "launcher_disconnect", 1.0, _uid=OWNER)

    current, rejected = _apply(entry)

    assert rejected == [None], "accepted"
    assert current.value("disconnects") == 1, "counted"


def test_storage_phases_come_only_from_root() -> None:
    """A migration phase record counts when root sent it and not otherwise."""
    root = telemetry_entry(
        "provisioning", "storage_phase", 1.0, storage_phase="copy", elapsed_seconds=12.5
    )
    other = telemetry_entry(
        "provisioning",
        "storage_phase",
        2.0,
        _uid=OWNER,
        storage_phase="copy",
        elapsed_seconds=99,
    )

    current, rejected = _apply(root, other)

    assert rejected == [None, lifecycle.REJECTED_UNTRUSTED], "only root is believed"
    assert current.value("phase_ms", "copy") == 12500, "root's duration counts"


def test_a_phase_outside_the_vocabulary_is_not_counted() -> None:
    """Only the fixed phases accumulate."""
    current = state.State()

    launcher_records.apply_storage_phase(
        current, {"storage_phase": "rm -rf /", "elapsed_seconds": 1.0}
    )
    launcher_records.apply_run(current, {"launch_result": "weird"})

    assert not current.counters, "off-vocabulary records leave no trace"


@pytest.mark.parametrize("bad", [True, "3.0", None])
def test_a_phase_duration_must_be_a_number(bad: object) -> None:
    """A boolean or text duration is ignored rather than coerced."""
    current = state.State()

    launcher_records.apply_run(
        current, {"launch_result": "attached", "socket_seconds": bad}
    )

    assert current.value("launches", "attached") == 1, "the launch is still counted"
    assert not current.counters.get("phase_count"), "the bad duration is not"


def test_launcher_counters_declare_their_whole_vocabulary_from_zero() -> None:
    """Every refusal category and phase is present before it ever happens."""
    families = {f.name: f for f in launcher_metrics.counters(state.State())}

    categories = {
        dict(s.labels)["category"]
        for s in families["codegraph_launcher_refusals_total"].samples
    }
    phases = {
        dict(s.labels)["phase"] for s in families["codegraph_phase_runs_total"].samples
    }
    assert categories == set(launcher_records.LAUNCHER_CATEGORIES), "all categories"
    assert phases == set(launcher_records.PHASES), "all phases"
    assert launcher_metrics.gauges(state.State()) == [], (
        "a phase never observed has no latest-duration gauge, not a zero"
    )


@pytest.mark.parametrize(
    "entry",
    [
        _launch(1.0),
        _launch(1.0, launch_result="bogus"),
        telemetry_entry("provisioning", "storage_phase", 1.0, _uid="0"),
        telemetry_entry(
            "provisioning", "storage_phase", 1.0, _uid="0", storage_phase="copy"
        ),
    ],
    ids=["run-no-result", "run-bad-result", "phase-nothing", "phase-no-duration"],
)
def test_a_trusted_record_with_nothing_usable_is_invalid(
    entry: dict[str, object],
) -> None:
    """A launcher or phase record that changes no counter is counted invalid."""
    current, rejected = _apply(entry)
    assert rejected == [lifecycle.REJECTED_INVALID], "the entry is invalid"
    assert current.counters == {}, "no counter may move"
