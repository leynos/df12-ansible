"""Tests of the block_volume module against a fake Scaleway API."""

from __future__ import annotations

import socket
import typing as typ

import pytest
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.module_test_utils import (
    fail_module,
    run_module,
)
from ansible_collections.df12.scaleway.plugins.modules import block_volume
from ansible_collections.df12.scaleway.tests.unit.plugins.modules.fake_scaleway import (
    BLOCK,
    SERVERS,
    TOKEN,
)

if typ.TYPE_CHECKING:
    from ansible_collections.df12.scaleway.tests.unit.plugins.modules.fake_scaleway import (
        FakeScaleway,
    )

WRONG_TOKEN = "wrong-secret"  # ruff: ignore[hardcoded-password-string] - fixture value.
ATTACHED = {"product_resource_id": "server-1", "status": "attached"}


def _args(scaleway: FakeScaleway, **overrides: object) -> dict[str, object]:
    """Return arguments for a 10 GB volume on ``server-1``."""
    return {
        "api_url": scaleway.url,
        "api_token": TOKEN,
        "zone": "fr-par-1",
        "project_id": "project-1",
        "name": "data",
        "size_gb": 10,
        "server_id": "server-1",
        **overrides,
    }


def test_missing_volume_is_created_and_attached(scaleway: FakeScaleway) -> None:
    """The first run creates and attaches; the second changes nothing."""
    first = run_module(block_volume, _args(scaleway, tags=["relay"]))
    assert first["changed"] is True, first
    assert first["device"] == "/dev/disk/by-id/scsi-0SCW_sbs_volume-volume-0", first
    attached = {
        "id": "volume-0",
        "name": "data",
        "size_gb": 10,
        "status": "in_use",
        "owners": ["server-1"],
    }
    assert first["volume"] == attached, "the state after the attachment is reported"
    creation = {
        "name": "data",
        "project_id": "project-1",
        "perf_iops": 5000,
        "from_empty": {"size": 10_000_000_000},
        "tags": ["relay"],
    }
    attachment = {"volume_id": "volume-0", "volume_type": "sbs_volume", "boot": False}
    expected = [(BLOCK, creation), (f"{SERVERS}server-1/attach-volume", attachment)]
    assert scaleway.changes == expected, "one creation and one attachment are sent"

    second = run_module(block_volume, _args(scaleway, tags=["relay"]))
    assert second["changed"] is False, second
    assert second["device"] == first["device"], second
    assert scaleway.changes == expected, "the second run must not change anything"


def test_detached_volume_is_reused(scaleway: FakeScaleway) -> None:
    """An existing volume keeps its data and is only attached."""
    scaleway.add_volume("data")
    result = run_module(block_volume, _args(scaleway))
    assert result["changed"] is True, result
    paths = [path for path, _ in scaleway.changes]
    assert paths == [f"{SERVERS}server-1/attach-volume"], paths


def test_similar_names_and_other_projects_are_ignored(scaleway: FakeScaleway) -> None:
    """Only an exact name in the same project identifies the volume."""
    for index in range(100):
        scaleway.add_volume(f"data-{index}")
    scaleway.add_volume("data", project_id="project-2")
    wanted = scaleway.add_volume("data", references=[ATTACHED], status="in_use")
    result = run_module(block_volume, _args(scaleway))
    assert result["changed"] is False, result
    device = f"/dev/disk/by-id/scsi-0SCW_sbs_volume-{wanted['id']}"
    assert result["device"] == device, "the second page is searched"


@pytest.mark.parametrize("exists", [True, False])
def test_check_mode_changes_nothing(scaleway: FakeScaleway, *, exists: bool) -> None:
    """Check mode predicts the change without sending it."""
    if exists:
        scaleway.add_volume("data")
    result = run_module(block_volume, _args(scaleway, _ansible_check_mode=True))
    assert result["changed"] is True, result
    assert bool(result["device"]) is exists, result
    assert scaleway.changes == [], "check mode must not change anything"


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"size": 20_000_000_000}, "does not resize"),
        ({"size": 10_500_000_000}, "holds 10.5 GB, not 10 GB"),
        (
            {"references": [{**ATTACHED, "product_resource_id": "server-2"}]},
            "another resource",
        ),
        ({"status": "error"}, "error status"),
        ({"references": [{**ATTACHED, "status": "error"}]}, "error status"),
    ],
)
@pytest.mark.parametrize("check_mode", [True, False])
def test_unsuitable_volume_is_refused(
    scaleway: FakeScaleway, fields: dict[str, object], message: str, *, check_mode: bool
) -> None:
    """A volume that may hold other data, or has failed, is left alone."""
    scaleway.add_volume("data", **fields)
    result = fail_module(block_volume, _args(scaleway, _ansible_check_mode=check_mode))
    assert message in str(result["msg"]), result
    assert scaleway.changes == [], "a refused volume must not change"


def test_ambiguous_name_is_refused(scaleway: FakeScaleway) -> None:
    """Two volumes with one name leave no safe choice."""
    scaleway.add_volume("data")
    scaleway.add_volume("data")
    result = fail_module(block_volume, _args(scaleway))
    assert "2 volumes are named data" in str(result["msg"]), result


@pytest.mark.parametrize(
    ("exists", "message"),
    [(False, "creating, not available"), (True, "updating, not attached")],
)
def test_stalled_transition_times_out(
    scaleway: FakeScaleway, *, exists: bool, message: str
) -> None:
    """The module reports the state it was left waiting in."""
    if exists:
        scaleway.add_volume("data")
    scaleway.reads_until_ready = 1_000_000
    result = fail_module(block_volume, _args(scaleway, wait_timeout=0))
    assert message in str(result["msg"]), result


def test_rerun_waits_for_an_unfinished_attachment(scaleway: FakeScaleway) -> None:
    """A rerun after a timeout neither succeeds early nor attaches again."""
    scaleway.add_volume("data")
    scaleway.reads_until_ready = 1_000_000
    for _ in range(2):
        result = fail_module(block_volume, _args(scaleway, wait_timeout=0))
        assert "updating, not attached" in str(result["msg"]), result
    scaleway.reads_until_ready = 0
    finished = run_module(block_volume, _args(scaleway))
    assert finished["changed"] is False, "the attachment was requested earlier"
    volume = typ.cast("dict[str, object]", finished["volume"])
    assert volume["status"] == "in_use", finished
    assert len(scaleway.changes) == 1, "the attachment is requested once"


def test_wait_timeout_reaches_the_policy(scaleway: FakeScaleway) -> None:
    """The timeout that ends a wait is the one given to the module."""
    scaleway.reads_until_ready = 1_000_000
    result = fail_module(block_volume, _args(scaleway, wait_timeout=1))
    assert "after 1 seconds" in str(result["msg"]), result


def test_performance_class_is_requested(scaleway: FakeScaleway) -> None:
    """A new volume has the performance class that was asked for."""
    run_module(block_volume, _args(scaleway, perf_iops=15000))
    _, creation = scaleway.changes[0]
    assert creation["perf_iops"] == 15000, creation


def test_token_is_read_from_the_environment(
    scaleway: FakeScaleway, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``SCW_SECRET_KEY`` supplies the token, and one of the two is required."""
    args = _args(scaleway)
    del args["api_token"]
    monkeypatch.setenv("SCW_SECRET_KEY", TOKEN)
    assert run_module(block_volume, dict(args))["changed"] is True, "it authenticates"
    monkeypatch.delenv("SCW_SECRET_KEY")
    result = fail_module(block_volume, dict(args))
    assert "missing required arguments: api_token" in str(result["msg"]), result


def test_answer_that_is_not_json_is_reported(scaleway: FakeScaleway) -> None:
    """A proxy's page in place of an answer fails without a traceback."""
    scaleway.garble = True
    result = fail_module(block_volume, _args(scaleway))
    assert "was not answered in JSON" in str(result["msg"]), result


def test_answer_without_an_expected_field_is_reported(scaleway: FakeScaleway) -> None:
    """A volume without a size fails without a traceback, and is left alone."""
    del scaleway.add_volume("data")["size"]
    result = fail_module(block_volume, _args(scaleway))
    assert "without a usable 'size' field" in str(result["msg"]), result
    assert not scaleway.changes, "nothing is changed after an unreadable answer"


@pytest.mark.parametrize(
    ("listing", "field"),
    [
        ({"volumes": {}, "total_count": 0}, "volumes"),
        ({"volumes": []}, "total_count"),
        ({"volumes": [], "total_count": "1"}, "total_count"),
    ],
)
def test_malformed_listing_creates_nothing(
    scaleway: FakeScaleway,
    monkeypatch: pytest.MonkeyPatch,
    listing: dict[str, object],
    field: str,
) -> None:
    """A listing that cannot be read is not taken for an empty project."""
    monkeypatch.setattr(scaleway, "listing", listing)
    result = fail_module(block_volume, _args(scaleway))
    assert f"without a usable {field!r} field" in str(result["msg"]), result
    assert not scaleway.changes, "no volume is requested"


def test_unreachable_api_is_reported(scaleway: FakeScaleway) -> None:
    """A closed port fails with the request that could not be sent."""
    args = _args(scaleway)
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
    result = fail_module(block_volume, {**args, "api_url": f"http://127.0.0.1:{port}"})
    assert f"GET {BLOCK}" in str(result["msg"]), result
    assert "failed with status -1" in str(result["msg"]), result


def test_api_errors_carry_the_reason_but_not_the_token(scaleway: FakeScaleway) -> None:
    """A refused request names the API's reason."""
    scaleway.refuse_attach = True
    refused = fail_module(block_volume, _args(scaleway))
    assert "volume cannot be attached" in str(refused["msg"]), refused
    denied = fail_module(block_volume, _args(scaleway, api_token=WRONG_TOKEN))
    assert "status 401" in str(denied["msg"]), denied
    assert WRONG_TOKEN not in str(denied["msg"]), "the token must stay private"
