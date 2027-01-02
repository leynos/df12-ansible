"""Run the Molecule archive-service tasks against a late journal.

``systemctl start --wait`` returns when the unit stops, which does not promise
that journald has stored the unit's output yet. These tests execute the actual
task file with controlled ``systemctl`` and ``journalctl`` commands, so the
wait for the status line and each condition of the final assertion are exercised
without a container.
"""

from __future__ import annotations

import json
import os
import sys
import typing as typ
from pathlib import Path

import pytest
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar
from hypothesis import example, given
from hypothesis import strategies as st
from role_harness import RoleHarness, RoleHarnessConfig
from test_yaml_task_utils import load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
TASKS = (
    REPO_ROOT / "ansible/ansible_collections/df12/buildlimits/roles/admission"
    "/molecule/rocky10/tasks/archive_service.yml"
)
UNIT = "buildlimits-outcome-archive.service"
_CURSOR = "s=0123456789abcdef;i=2a;b=fedcba9876543210;m=1;t=2;x=3"
# The commands the tasks may run, in order: another unit, another manager or
# another journal query is refused.
_COMMANDS = [
    ["journalctl", "--no-pager", "--lines=0", "--show-cursor"],
    ["systemctl", "--user", "start", "--wait", UNIT],
    ["systemctl", "--user", "show", UNIT, "--property=Result,ExecMainStatus"],
    [
        "journalctl",
        "--no-pager",
        "--output=cat",
        f"--after-cursor={_CURSOR}",
        "_UID=1000",
        f"_SYSTEMD_USER_UNIT={UNIT}",
    ],
]
# What the archive leaves behind when it works.
_WORKING = {
    "position": f"-- cursor: {_CURSOR}",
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

command = [Path(sys.argv[0]).name, *sys.argv[1:]]
with Path(os.environ["ARCHIVE_TEST_CALLS"]).open("a") as calls:
    calls.write(json.dumps(command) + "\\n")
position, start, show, read = json.loads(os.environ["ARCHIVE_TEST_COMMANDS"])
if command == position:
    print("-- No entries --", outcome["position"], sep="\\n")
elif command == read:
    reads = Path(os.environ["ARCHIVE_TEST_READS"])
    count = int(reads.read_text() or "0") + 1
    reads.write_text(str(count))
    if count >= int(os.environ["ARCHIVE_TEST_LINE_AT"]):
        print(outcome["journal"])
elif command == show:
    print("Result=" + outcome["result"])
    print("ExecMainStatus=" + outcome["main_status"])
elif command == start:
    sys.exit(int(outcome["rc"]))
else:
    sys.exit("unexpected command: " + " ".join(command))
"""


class _Run(typ.NamedTuple):
    """One controlled run of the task file and the commands it ran."""

    succeeded: bool
    reads: int
    calls: list[list[str]]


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
        Whether the tasks passed, how often the journal was read for the
        unit's output, and every command in order.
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
    calls = tmp_path / "calls"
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
                "ARCHIVE_TEST_CALLS": str(calls),
                "ARCHIVE_TEST_COMMANDS": json.dumps(_COMMANDS),
                "ARCHIVE_TEST_OUTCOME": json.dumps(_WORKING | (outcome or {})),
            },
        ),
    )
    result = harness.converge({
        "admission_archive_service_uid": "1000",
        # The journal read escalates on a real host; the double needs no root.
        "ansible_become": False,
    })
    return _Run(
        result.is_successful(),
        int(reads.read_text(encoding="utf-8") or "0"),
        [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()],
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
    """The position is taken first, and each command names the archive unit."""
    run = _run(tmp_path)

    assert run.succeeded, "a working archive must pass"
    assert run.calls == _COMMANDS, "another unit, manager or position was used"


def test_a_missing_journal_position_stops_the_check(tmp_path: Path) -> None:
    """Without a cursor, an earlier run's line could not be told apart."""
    run = _run(tmp_path, {"position": ""})

    assert not run.succeeded, "the check must not continue without a position"
    assert run.calls == _COMMANDS[:1], "the unit must not be started"


def _assertion_passes(rc: int, result: str, main_status: int, journal: str) -> bool:
    """Evaluate the scenario's own final assertion over one outcome."""
    task = load_yaml_tasks(TASKS)[-1]
    assertion = typ.cast("dict[str, list[str]]", task["ansible.builtin.assert"])
    templar = Templar(
        loader=DataLoader(),
        variables={
            "admission_verify_archive_service": {"rc": rc},
            "admission_verify_archive_result": {
                "stdout": f"Result={result}\nExecMainStatus={main_status}"
            },
            "admission_verify_archive_journal": {"stdout": journal},
        },
    )
    return all(
        str(
            templar.template("{% if " + condition + " %}True{% else %}False{% endif %}")
        )
        == "True"
        for condition in assertion["that"]
    )


# The values systemd documents for `Result`.
_RESULTS = st.sampled_from([
    "success",
    "success",
    "exit-code",
    "signal",
    "timeout",
    "core-dump",
    "oom-kill",
    "resources",
])
_STATUSES = st.one_of(st.just(0), st.integers(0, 255))
_JOURNAL_LINES = st.sampled_from([
    "status: ok",
    "status: ok",
    "status: failed",
    "status: okay",
    " status: ok",
    "reason: unreadable",
    "history: 0 records",
    "",
])
_JOURNALS = st.lists(_JOURNAL_LINES, max_size=4).map("\n".join)


@given(rc=_STATUSES, result=_RESULTS, main_status=_STATUSES, journal=_JOURNALS)
@example(rc=0, result="success", main_status=0, journal="status: ok")
@example(rc=1, result="success", main_status=0, journal="status: ok")
@example(rc=0, result="exit-code", main_status=0, journal="status: ok")
@example(rc=0, result="success", main_status=1, journal="status: ok")
@example(rc=0, result="success", main_status=0, journal="status: okay")
@example(
    rc=0, result="success", main_status=0, journal="status: ok\nreason: unreadable"
)
def test_the_assertion_passes_only_a_wholly_clean_run(
    rc: int, result: str, main_status: int, journal: str
) -> None:
    """Every sign must be clean, with an ok line and nothing unreadable."""
    expected = (
        rc == 0
        and result == "success"
        and main_status == 0
        and "status: ok" in journal.split("\n")
        and "unreadable" not in journal
    )

    assert _assertion_passes(rc, result, main_status, journal) is expected, (
        f"rc={rc} {result} {main_status} {journal!r}"
    )
