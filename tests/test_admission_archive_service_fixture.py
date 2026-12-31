"""Run the Molecule archive-service tasks against a late journal.

``systemctl start --wait`` returns when the unit stops, which does not promise
that journald has stored the unit's output yet. These tests execute the actual
task file with controlled ``systemctl`` and ``journalctl`` commands, so the
wait for the status line and each condition of the final assertion are exercised
without a container.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import typing as typ
from pathlib import Path

import pytest
from role_harness import RoleHarness, RoleHarnessConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
TASKS = (
    REPO_ROOT / "ansible/ansible_collections/df12/buildlimits/roles/admission"
    "/molecule/rocky10/tasks/archive_service.yml"
)
UNIT = "buildlimits-outcome-archive.service"
# What the archive leaves behind when it works.
_WORKING = {
    "rc": "0",
    "result": "success",
    "main_status": "0",
    "journal": "status: ok",
}
_COMMAND = """\
import json
import os
import sys
from pathlib import Path

outcome = json.loads(os.environ["ARCHIVE_TEST_OUTCOME"])

name = Path(sys.argv[0]).name
if name == "journalctl":
    reads = Path(os.environ["ARCHIVE_TEST_READS"])
    count = int(reads.read_text() or "0") + 1
    reads.write_text(str(count))
    Path(os.environ["ARCHIVE_TEST_QUERY"]).write_text(json.dumps(sys.argv[1:]))
    if count >= int(os.environ["ARCHIVE_TEST_LINE_AT"]):
        print(outcome["journal"])
elif "show" in sys.argv:
    print("Result=" + outcome["result"])
    print("ExecMainStatus=" + outcome["main_status"])
elif "start" in sys.argv:
    sys.exit(int(outcome["rc"]))
"""


class _Run(typ.NamedTuple):
    """One controlled run of the task file and the journal reads it made."""

    succeeded: bool
    reads: int
    query: list[str]


def _run(
    tmp_path: Path, outcome: dict[str, str] | None = None, *, line_at: int = 1
) -> _Run:
    """Converge the task file against a unit that ends as described.

    Parameters
    ----------
    tmp_path : Path
        Directory for the controlled commands and their records.
    outcome : dict[str, str] | None
        Replacements for the values in `_WORKING`.
    line_at : int
        The journal read that first shows the unit's output.

    Returns
    -------
    _Run
        Whether the tasks passed, how often the journal was read, and with
        which arguments.
    """
    collections = tmp_path / "ansible_collections"
    role = collections / "fixture/admission/roles/archive/tasks"
    role.mkdir(parents=True)
    (role / "main.yml").write_bytes(TASKS.read_bytes())
    binary = tmp_path / "bin"
    binary.mkdir()
    script = binary / "controlled-command"
    script.write_text(f"#!{sys.executable}\n{_COMMAND}", encoding="utf-8")
    script.chmod(0o755)
    for name in ("systemctl", "journalctl"):
        (binary / name).symlink_to(script)
    reads = tmp_path / "reads"
    reads.write_text("", encoding="utf-8")
    query = tmp_path / "query"
    state = tmp_path / "state"
    state.mkdir()
    harness = RoleHarness(
        state,
        "fixture.admission.archive",
        config=RoleHarnessConfig(
            collections_path=collections,
            repo_root=tmp_path,
            extra_envvars={
                "PATH": f"{binary}{os.pathsep}{os.environ['PATH']}",
                "ARCHIVE_TEST_READS": str(reads),
                "ARCHIVE_TEST_LINE_AT": str(line_at),
                "ARCHIVE_TEST_QUERY": str(query),
                "ARCHIVE_TEST_OUTCOME": json.dumps(_WORKING | (outcome or {})),
            },
        ),
    )
    result = harness.converge({
        "admission_verify_uid": {"stdout": "1000"},
        # The journal read escalates on a real host; the double needs no root.
        "ansible_become": False,
    })
    return _Run(
        result.is_successful(),
        int(reads.read_text(encoding="utf-8")),
        json.loads(query.read_text(encoding="utf-8")),
    )


@pytest.mark.parametrize("line_at", [1, 3], ids=["stored-at-once", "stored-late"])
def test_the_status_line_is_awaited(tmp_path: Path, line_at: int) -> None:
    """A status line that journald stores late still passes the check."""
    run = _run(tmp_path, line_at=line_at)

    assert run.succeeded, f"an ok run was rejected after {run.reads} reads"
    assert run.reads == line_at, "stop reading once the status line is present"


@pytest.mark.parametrize(
    ("line_at", "journal", "reads"),
    [(10_000, "status: ok", 10), (1, "status: failed", 1)],
    ids=["never-logged", "failed-run"],
)
def test_a_run_without_an_ok_line_still_fails(
    tmp_path: Path, line_at: int, journal: str, reads: int
) -> None:
    """The wait is bounded, and a reported failure is rejected at once."""
    run = _run(tmp_path, {"journal": journal}, line_at=line_at)

    assert not run.succeeded, "a run without `status: ok` must be rejected"
    assert run.reads == reads, "the wait for the status line must be bounded"


@pytest.mark.parametrize(
    "outcome",
    [
        pytest.param({"rc": "1"}, id="start-failed"),
        pytest.param({"result": "exit-code"}, id="unit-failed"),
        pytest.param({"main_status": "1"}, id="process-failed"),
        pytest.param(
            {"journal": "status: ok\nreason: unreadable"}, id="store-unreadable"
        ),
    ],
)
def test_one_sign_of_failure_outweighs_an_ok_line(
    tmp_path: Path, outcome: dict[str, str]
) -> None:
    """Each condition of the assertion rejects a run that the others accept."""
    run = _run(tmp_path, outcome)

    assert not run.succeeded, f"a run with {outcome} must be rejected"


def test_only_this_run_of_the_unit_is_read(tmp_path: Path) -> None:
    """Another user's, another unit's or an earlier line must not count."""
    run = _run(tmp_path)

    assert run.succeeded, "a working archive must pass"
    assert "_UID=1000" in run.query, "only the owner's output"
    assert f"_SYSTEMD_USER_UNIT={UNIT}" in run.query, "only the archive's output"
    since = [argument for argument in run.query if argument.startswith("--since=")]
    assert len(since) == 1, "one lower bound"
    bound = dt.datetime.strptime(since[0], "--since=%Y-%m-%d %H:%M:%S").astimezone()
    age = dt.datetime.now(tz=dt.UTC) - bound
    assert dt.timedelta(0) <= age < dt.timedelta(minutes=10), "nothing earlier"
