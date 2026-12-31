"""Run the Molecule archive-service tasks against a late journal.

``systemctl start --wait`` returns when the unit stops, which does not promise
that journald has stored the unit's output yet. These tests execute the actual
task file with controlled ``systemctl`` and ``journalctl`` commands, so the
wait for the status line is exercised without a container.
"""

from __future__ import annotations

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
_COMMAND = """\
import os
import sys
from pathlib import Path

name = Path(sys.argv[0]).name
if name == "journalctl":
    reads = Path(os.environ["ARCHIVE_TEST_READS"])
    count = int(reads.read_text() or "0") + 1
    reads.write_text(str(count))
    if count >= int(os.environ["ARCHIVE_TEST_LINE_AT"]):
        print("status: " + os.environ["ARCHIVE_TEST_STATUS"])
elif "show" in sys.argv:
    print("Result=success")
    print("ExecMainStatus=0")
"""


class _Run(typ.NamedTuple):
    """One controlled run of the task file and the journal reads it made."""

    succeeded: bool
    reads: int


def _run(tmp_path: Path, *, line_at: int, status: str = "ok") -> _Run:
    """Converge the task file with a journal that logs on the given read.

    Returns
    -------
    _Run
        Whether the tasks passed, and how often the journal was read.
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
                "ARCHIVE_TEST_STATUS": status,
            },
        ),
    )
    result = harness.converge({
        "admission_verify_uid": {"stdout": "1000"},
        # The journal read escalates on a real host; the double needs no root.
        "ansible_become": False,
    })
    return _Run(result.is_successful(), int(reads.read_text(encoding="utf-8")))


@pytest.mark.parametrize("line_at", [1, 3], ids=["stored-at-once", "stored-late"])
def test_the_status_line_is_awaited(tmp_path: Path, line_at: int) -> None:
    """A status line that journald stores late still passes the check."""
    run = _run(tmp_path, line_at=line_at)

    assert run.succeeded, f"an ok run was rejected after {run.reads} reads"
    assert run.reads == line_at, "stop reading once the status line is present"


@pytest.mark.parametrize(
    ("line_at", "status", "reads"),
    [(10_000, "ok", 10), (1, "failed", 1)],
    ids=["never-logged", "failed-run"],
)
def test_a_run_without_an_ok_line_still_fails(
    tmp_path: Path, line_at: int, status: str, reads: int
) -> None:
    """The wait is bounded, and a reported failure is rejected at once."""
    run = _run(tmp_path, line_at=line_at, status=status)

    assert not run.succeeded, "a run without `status: ok` must be rejected"
    assert run.reads == reads, "the wait for the status line must be bounded"
