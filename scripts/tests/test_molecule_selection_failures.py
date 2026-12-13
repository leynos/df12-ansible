"""Every way the selection can fail ends in the whole suite, with the cause named.

A failed selection must never become a skipped test. Each case breaks one input
the selector depends on and asserts two things: everything runs, and the reason
says what broke, so a reader of the job summary can fix it.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import molecule_scenario_selector as selector
import pytest
from molecule_selection_repo import branch, git_repository, makefile, role, write

if typ.TYPE_CHECKING:
    import collections.abc as cabc

USER = "ansible/ansible_collections/df12/workstation/roles/user"
SYSTEM = "ansible/ansible_collections/df12/workstation/roles/system"
LINT_LIST = "LINT = a.py\n"


@pytest.fixture(name="repo")
def repo_fixture(tmp_path: Path) -> Path:
    """Return a git repository on ``main`` with two roles and a lint list."""
    role(tmp_path, USER)
    role(tmp_path, SYSTEM)
    makefile(
        tmp_path,
        {"user-rocky10": (USER, "rocky10"), "system-rocky10": (SYSTEM, "rocky10")},
        extra=LINT_LIST,
    )
    git_repository(tmp_path)
    return tmp_path


def _failing(command: str, *, containing: str = "") -> selector.CommandRunner:
    """Return a runner that fails one command and runs the rest for real."""

    def run(argv: cabc.Sequence[str]) -> selector.CommandResult:
        """Fail the chosen command; run any other for real."""
        if argv[0] == command and containing in " ".join(argv):
            return selector.CommandResult(2, stderr=f"{command} exploded")
        return selector.run_command(argv)

    return run


def _select(
    repo: Path, head: str, runner: selector.CommandRunner
) -> selector.Selection:
    """Run the pull request selection of *head* against ``main`` through *runner*."""
    return selector.select_for_event(
        repo, "pull_request", selector.Refs("main", head), runner
    )


def test_a_failed_merge_base_runs_everything_and_names_the_command(
    repo: Path,
) -> None:
    """When git cannot find the merge base the suite runs and says why."""
    head = branch(repo, "work", {"docs/guide.md": "x\n"})
    result = _select(repo, head, _failing("git", containing="merge-base"))
    assert result.run_all, "a failed git merge-base must not skip the gate"
    assert result.targets == (
        "molecule-scenario-user-rocky10",
        "molecule-scenario-system-rocky10",
    ), "every scenario runs"
    assert "git merge-base" in result.reason, "the reason names the failed command"
    assert "git exploded" in result.reason, "and carries its error output"


def test_a_failed_makefile_dry_run_runs_everything_and_names_the_command(
    repo: Path,
) -> None:
    """When ``make -n`` fails the Makefile cannot be proved harmless."""
    text = (repo / "Makefile").read_text().replace("-s rocky10", "-s rocky10 -d x", 1)
    head = branch(repo, "recipe", {"Makefile": text})
    result = _select(repo, head, _failing("make"))
    assert result.run_all, "an unreadable Makefile comparison runs the suite"
    assert "make -n" in result.reason, "the reason names the failed command"
    assert "make exploded" in result.reason, "and carries its error output"


def test_a_failed_makefile_read_runs_everything(repo: Path) -> None:
    """When git cannot show a Makefile revision the comparison fails safe."""
    head = branch(repo, "lint", {"Makefile": (repo / "Makefile").read_text() + "\n"})
    result = _select(repo, head, _failing("git", containing="show"))
    assert result.run_all, "the Makefile cannot be compared"
    assert "git show" in result.reason, "the reason names the failed command"


def test_an_unreadable_role_file_runs_everything_and_names_it(repo: Path) -> None:
    """A role file the graph cannot decode runs the suite and is named."""
    blob = repo / USER / "files" / "blob.bin"
    blob.parent.mkdir()
    blob.write_bytes(b"\xff\xfe\x00")
    result = selector.select_for_event(repo, "pull_request")
    assert result.run_all, "an unreadable file must not hide a dependency"
    assert "graph unreadable" in result.reason, "the failure is the graph's"
    assert "files/blob.bin" in result.reason, "the reason names the file"


def test_invalid_yaml_in_a_scenario_runs_everything_and_names_it(repo: Path) -> None:
    """A YAML error inside a scenario's own tree runs the suite and is named."""
    write(repo, f"{USER}/molecule/rocky10/prepare.yml", "key: [unclosed\n")
    result = selector.select_for_event(repo, "pull_request")
    assert result.run_all, "unparsed YAML could hide a role reference"
    assert "invalid YAML" in result.reason, "the reason says what is wrong"
    assert "prepare.yml" in result.reason, "and where"


def test_a_multi_line_reason_is_written_as_one_output_line(tmp_path: Path) -> None:
    """A reason quoting multi-line error text must not break the output file.

    The runner reads ``key=value`` lines, so a newline inside the reason would
    leave a line that is not an assignment and fail the select job.
    """
    reason = "graph unreadable: invalid YAML in a.yml: line 1\n  could not find\n\n"
    out = tmp_path / "out.txt"

    selector._write_outputs(selector.Selection((), run_all=True, reason=reason), out)

    lines = out.read_text(encoding="utf-8").splitlines()
    assert all("=" in line for line in lines), (
        f"every output line is an assignment: {lines}"
    )
    values = dict(line.split("=", 1) for line in lines)
    assert values["reason"] == (
        "graph unreadable: invalid YAML in a.yml: line 1 could not find"
    ), "the reason keeps its words on one line"
    assert values["mode"] == "all", "the other outputs are unaffected"
