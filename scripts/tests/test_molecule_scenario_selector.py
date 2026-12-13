"""The selector over a real git history: merge bases, events and the Makefile.

A pull request is compared with the merge base it shares with its base, not
with its previous push, so a documentation commit on top of a role commit still
selects the role's scenario. Everything but a pull request runs the full suite,
and anything that cannot be read fails safe to the full suite too.
"""

from __future__ import annotations

import json
from pathlib import Path

import molecule_scenario_selector as selector
import pytest
from molecule_selection_repo import commit, git_repository, makefile, role, write

USER = "ansible/ansible_collections/df12/workstation/roles/user"
SYSTEM = "ansible/ansible_collections/df12/workstation/roles/system"
USER_TARGET = "molecule-scenario-user-rocky10"
SYSTEM_TARGET = "molecule-scenario-system-rocky10"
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
    write(tmp_path, "docs/guide.md", "one\n")
    git_repository(tmp_path)
    return tmp_path


def _branch(repo: Path, name: str, edits: dict[str, str]) -> str:
    """Commit *edits* on a new branch from ``main`` and return its head sha."""
    commit(repo, ["checkout", "-q", "-b", name, "main"])
    for relative, text in edits.items():
        write(repo, relative, text)
    commit(repo, ["add", "-A"])
    commit(repo, ["commit", "-q", "-m", name])
    return commit(repo, ["rev-parse", "HEAD"]).strip()


def _select(repo: Path, head: str, event: str = "pull_request") -> selector.Selection:
    """Run the selection the workflow runs for *head* against ``main``."""
    return selector.select_for_event(repo, event, selector.Refs("main", head))


def test_a_documentation_commit_after_a_role_commit_still_selects_the_role(
    repo: Path,
) -> None:
    """The comparison is with the merge base, so the last push cannot hide a role."""
    _branch(
        repo, "work", {f"{USER}/tasks/main.yml": "- ansible.builtin.debug: {x: 1}\n"}
    )
    write(repo, "docs/guide.md", "two\n")
    commit(repo, ["add", "-A"])
    commit(repo, ["commit", "-q", "-m", "docs only"])
    head = commit(repo, ["rev-parse", "HEAD"]).strip()
    assert commit(repo, ["diff", "--name-only", "HEAD~1", "HEAD"]).split() == [
        "docs/guide.md"
    ], "the last push alone is documentation"
    assert _select(repo, head).targets == (USER_TARGET,), (
        "but the PR still selects user"
    )


def test_a_documentation_only_change_selects_nothing(repo: Path) -> None:
    """A docs-only pull request skips Molecule with a reason."""
    head = _branch(repo, "docs", {"docs/guide.md": "changed\n"})
    result = _select(repo, head)
    assert (result.targets, result.run_all) == ((), False), "nothing selected"
    assert "only documentation and tests" in result.reason, "reason names why"


def test_deleted_paths_count_as_changes(repo: Path) -> None:
    """Deleting a role file selects its scenario."""
    commit(repo, ["checkout", "-q", "-b", "gone", "main"])
    (repo / USER / "tasks/main.yml").unlink()
    commit(repo, ["add", "-A"])
    commit(repo, ["commit", "-q", "-m", "delete"])
    head = commit(repo, ["rev-parse", "HEAD"]).strip()
    assert _select(repo, head).targets == (USER_TARGET,), "a deletion is a change"


@pytest.mark.parametrize("event", ["push", "schedule", "workflow_dispatch"])
def test_other_events_run_the_full_suite(repo: Path, event: str) -> None:
    """Only a pull request is narrowed; every other event runs everything."""
    result = _select(repo, "main", event)
    assert result.run_all, f"{event} runs the suite"
    assert result.targets == (USER_TARGET, SYSTEM_TARGET), "every scenario"
    assert event in result.reason, "the reason names the event"


def test_an_unreadable_diff_runs_everything(repo: Path) -> None:
    """A base the history lacks must not become a skipped test."""
    result = selector.select_for_event(
        repo, "pull_request", selector.Refs("no-such-ref", "HEAD")
    )
    assert result.run_all, "fail safe"
    assert "diff unreadable" in result.reason, "the reason says so"


def test_an_unreadable_graph_runs_everything(tmp_path: Path) -> None:
    """A repository the graph cannot read runs the whole suite."""
    write(tmp_path, "Makefile", "all:\n")
    result = selector.select_for_event(tmp_path, "pull_request")
    assert result.run_all, "fail safe"
    assert "graph unreadable" in result.reason, "the reason says so"
    out = tmp_path / "out.txt"
    selector._write_outputs(result, out)
    lines = dict(line.split("=", 1) for line in out.read_text().splitlines())
    assert (lines["mode"], lines["count"]) == ("all", "0"), (
        "the workflow reads mode=all with no listed targets, and runs the gate"
    )


def test_a_makefile_change_that_leaves_the_gate_alone_selects_nothing(
    repo: Path,
) -> None:
    """Editing a lint list changes no gate command, so no scenario runs."""
    text = (repo / "Makefile").read_text().replace(LINT_LIST, "LINT = a.py b.py\n")
    head = _branch(repo, "lint", {"Makefile": text})
    result = _select(repo, head)
    assert not result.run_all, "the Makefile edit is not shared infrastructure here"
    assert not result.targets, "and no scenario is affected"


def test_a_makefile_change_to_a_scenario_recipe_runs_everything(repo: Path) -> None:
    """Editing a scenario recipe changes the gate, so everything runs."""
    text = (
        (repo / "Makefile").read_text().replace("-s rocky10", "-s rocky10 -d podman", 1)
    )
    head = _branch(repo, "recipe", {"Makefile": text})
    assert _select(repo, head).run_all, "a changed gate command runs the suite"


def test_the_gate_dry_run_pins_the_instance_suffix(repo: Path) -> None:
    """Two dry runs of one Makefile are identical, so a diff means a real change."""
    graph = selector.build_graph(repo)
    text = (
        (repo / "Makefile")
        .read_text()
        .replace("-s rocky10", "-s rocky10 --suffix=$(MOLECULE_INSTANCE_SUFFIX)", 1)
    )
    first = selector._gate_commands(selector.run_command, repo, text, graph)
    second = selector._gate_commands(selector.run_command, repo, text, graph)
    assert "--suffix=selection" in first, "the dry run carries the pinned suffix"
    assert first == second, "and is deterministic"


def test_github_output_carries_the_selection(repo: Path, tmp_path: Path) -> None:
    """The workflow outputs hold targets, count, mode and reason."""
    head = _branch(
        repo, "work", {f"{USER}/tasks/main.yml": "- ansible.builtin.debug: {y: 2}\n"}
    )
    out = tmp_path / "out.txt"
    code = selector.main([
        "--repo",
        str(repo),
        "--event",
        "pull_request",
        "--base-sha",
        "main",
        "--head-sha",
        head,
        "--github-output",
        str(out),
    ])
    lines = dict(line.split("=", 1) for line in out.read_text().splitlines())
    assert code == 0, "success"
    assert lines["scenarios"] == USER_TARGET, "one scenario"
    assert (lines["count"], lines["mode"]) == ("1", "subset"), "subset of one"


def test_nothing_selected_reports_mode_none(repo: Path, tmp_path: Path) -> None:
    """With no scenarios the output says so and the target list is empty."""
    head = _branch(repo, "docs", {"docs/guide.md": "x\n"})
    out = tmp_path / "out.txt"
    selector.main([
        "--repo",
        str(repo),
        "--base-sha",
        "main",
        "--head-sha",
        head,
        "--github-output",
        str(out),
    ])
    lines = dict(line.split("=", 1) for line in out.read_text().splitlines())
    assert (lines["count"], lines["mode"], lines["scenarios"]) == ("0", "none", ""), (
        "an empty selection is explicit"
    )


def test_the_graph_table_prints_as_json(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--graph`` prints the role to dependants table."""
    assert selector.main(["--repo", str(repo), "--graph"]) == 0, "success"
    table = json.loads(capsys.readouterr().out)
    assert table == {
        USER: [USER_TARGET],
        SYSTEM: [SYSTEM_TARGET],
    }, "each role maps to the scenarios that reach it"
