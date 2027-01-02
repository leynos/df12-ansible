"""The Molecule check of the pool after a move fails when a field is missing.

The scenario runs only in CI, so its assertion is run here against planted
status documents.
"""

from __future__ import annotations

import base64
import json
import typing as typ

import pytest
from admission_package_install import ADMISSION_ROLE, run

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from role_harness import RoleHarness

REV = "a" * 40
FIFO = "/run/guild-upgrade-fifo"
BASE = {"capacity": 1, "device": FIFO}
BACKEND = {**BASE, "pool_backend": "guildmaster"}


class Planted(typ.NamedTuple):
    """One status document and what the assertion must make of it."""

    status: cabc.Mapping[str, object]
    names_backend: bool
    passes: bool


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(Planted(BACKEND, names_backend=True, passes=True), id="candidate"),
        pytest.param(Planted(BASE, names_backend=False, passes=True), id="pin"),
        pytest.param(
            Planted(BASE, names_backend=True, passes=False), id="backend-missing"
        ),
        pytest.param(
            Planted({"device": FIFO}, names_backend=False, passes=False),
            id="capacity-missing",
        ),
        pytest.param(
            Planted({"capacity": 1}, names_backend=False, passes=False),
            id="device-missing",
        ),
        pytest.param(
            Planted({}, names_backend=False, passes=False), id="everything-missing"
        ),
        pytest.param(
            Planted(
                {**BACKEND, "pool_backend": "local"}, names_backend=True, passes=False
            ),
            id="local",
        ),
        pytest.param(
            Planted({**BACKEND, "capacity": 2}, names_backend=True, passes=False),
            id="capacity-changed",
        ),
    ],
)
def test_the_pool_assertion_demands_every_field(
    case: Planted, tmp_path: Path, pool_harness: RoleHarness
) -> None:
    """A missing field never compares equal to another missing field."""
    receipt = f'requirements = [{{ git = "https://example.invalid/b?rev={REV}" }}]'
    result = run(
        pool_harness,
        {
            "admission_home": str(tmp_path),
            "admission_verify_slots": 1,
            "admission_verify_fifo": FIFO,
            "admission_verify_move": {
                "label": "planted",
                "rev": REV,
                "names_backend": case.names_backend,
            },
            "admission_verify_move_after": {"stdout": json.dumps(case.status)},
            "admission_verify_move_receipt": {
                "content": base64.b64encode(receipt.encode()).decode()
            },
        },
    )

    assert result.is_successful() is case.passes, result


def test_the_assertion_file_is_the_one_the_scenario_includes() -> None:
    """The planted runs check the task the scenario really runs."""
    move = ADMISSION_ROLE / "molecule/rocky10/tasks/release_move.yml"

    assert "include_tasks: release_pool.yml" in move.read_text("utf-8"), "included"
