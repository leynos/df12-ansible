"""Exercise the rendered Weave command with real Git in isolated repositories."""

import json
import os
import subprocess
import sys
from pathlib import Path

from test_yaml_task_utils import find_yaml_task, load_yaml_tasks
from weave_driver_command import render_weave_driver_command

ROOT = Path(__file__).resolve().parents[1]


def _git(repo: Path, environment: dict[str, str], *arguments: str) -> str:
    """Run Git only inside the disposable test repository."""
    return subprocess.run(
        ["git", "-C", str(repo), *arguments],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    ).stdout.strip()


def test_driver_command_quotes_home_and_preserves_git_operands(tmp_path: Path) -> None:
    """Real Git must pass one pathname and set events despite spaces and quotes."""
    home = tmp_path / "owner's home"
    binary = home / ".cargo/bin/weave-driver"
    binary.parent.mkdir(parents=True)
    receipt = tmp_path / "driver-receipt.json"
    binary.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "Path(os.environ['WEAVE_TEST_RECEIPT']).write_text(json.dumps({"
        "'args': sys.argv[1:], 'event': os.environ.get('WEAVE_EVENT')}))\n"
        # Wiring test only: the stub deliberately leaves ours unchanged.
        "raise SystemExit(0)\n",
        encoding="utf-8",
    )
    binary.chmod(0o755)
    repo = tmp_path / "repository"
    repo.mkdir()
    environment = {
        "PATH": os.environ["PATH"],
        "LC_ALL": "C",
        "HOME": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "WEAVE_TEST_RECEIPT": str(receipt),
    }
    _git(repo, environment, "init", "--template=", "--initial-branch=main")
    _git(repo, environment, "config", "user.name", "Weave fixture")
    _git(repo, environment, "config", "user.email", "weave@example.invalid")
    _git(repo, environment, "config", "commit.gpgsign", "false")
    task = find_yaml_task(
        load_yaml_tasks(
            ROOT
            / "ansible/ansible_collections/df12/workstation/roles/weave/tasks/main.yml"
        ),
        "Configure weave merge driver command",
    )
    command = render_weave_driver_command(task, home=str(home))
    _git(repo, environment, "config", "merge.weave.driver", command)
    (repo / ".gitattributes").write_text("*.rs merge=weave\n", encoding="utf-8")
    source = repo / "source's file.rs"
    source.write_text("base\n", encoding="utf-8")
    _git(repo, environment, "add", ".")
    _git(repo, environment, "commit", "-m", "Base fixture")
    _git(repo, environment, "checkout", "-b", "other")
    source.write_text("theirs\n", encoding="utf-8")
    _git(repo, environment, "commit", "-am", "Other fixture")
    _git(repo, environment, "checkout", "main")
    source.write_text("ours\n", encoding="utf-8")
    _git(repo, environment, "commit", "-am", "Our fixture")
    _git(repo, environment, "merge", "--no-edit", "other")
    observed = json.loads(receipt.read_text(encoding="utf-8"))
    assert observed["event"] == "1", (
        "Real Git must pass one pathname and set events despite spaces and quotes."
    )
    assert len(observed["args"]) == 5, (
        "Real Git must pass one pathname and set events despite spaces and quotes."
    )
    assert observed["args"][3:] == ["7", source.name], (
        "Real Git must pass one pathname and set events despite spaces and quotes."
    )
