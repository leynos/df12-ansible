"""Tests of the block_volume module against a fake Scaleway API."""

from __future__ import annotations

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
ATTACHED = {"product_resource_id": "server-1"}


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
        ({"references": [{"product_resource_id": "server-2"}]}, "another resource"),
        ({"status": "error"}, "error status"),
    ],
)
def test_unsuitable_volume_is_refused(
    scaleway: FakeScaleway, fields: dict[str, object], message: str
) -> None:
    """A volume that may hold other data is left alone."""
    scaleway.add_volume("data", **fields)
    result = fail_module(block_volume, _args(scaleway))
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
    [(False, "creating, not available"), (True, "updating, not in_use")],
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


def test_api_errors_carry_the_reason_but_not_the_token(scaleway: FakeScaleway) -> None:
    """A refused request names the API's reason."""
    scaleway.refuse_attach = True
    refused = fail_module(block_volume, _args(scaleway))
    assert "volume cannot be attached" in str(refused["msg"]), refused
    denied = fail_module(block_volume, _args(scaleway, api_token=WRONG_TOKEN))
    assert "status 401" in str(denied["msg"]), denied
    assert WRONG_TOKEN not in str(denied["msg"]), "the token must stay private"
