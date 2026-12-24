"""Behavioural tests for dry runs of the role's subagent-script tasks.

They run the ``agent_tools`` role's own tasks in Ansible's check mode, through
the temporary home that ``agent_tools_subagent_scripts_harness.py`` builds, and
check what the run reports and that it writes nothing.
"""

from __future__ import annotations

import pytest
from agent_tools_subagent_scripts_harness import (
    MANIFEST_SCRIPTS,
    ScriptsHost,
    make_host,
)


@pytest.fixture(name="host")
def fixture_host(tmp_path_factory: pytest.TempPathFactory) -> ScriptsHost:
    """Return a managed home that a dry run must leave as it is."""
    return make_host(tmp_path_factory.mktemp("dry-run"))


def test_check_mode_without_bin_directory_writes_nothing(host: ScriptsHost) -> None:
    """A dry run succeeds on a home that has no ``~/.local/bin`` yet."""
    host.write_manifest(MANIFEST_SCRIPTS)

    run = host.run(check=True)

    assert run.rc == 0, run.failures
    assert ".local/bin does not exist" in run.reports, run.reports
    assert not host.bin_dir.exists(), "check mode must not write"


@pytest.mark.parametrize("linked", [False, True], ids=["directory", "linked"])
def test_check_mode_with_bin_directory_reports_without_writing(
    host: ScriptsHost, linked: bool
) -> None:
    """A dry run reports each pending script and removal, and performs neither."""
    host.write_manifest(MANIFEST_SCRIPTS)
    if linked:
        (host.home / "bin").mkdir(parents=True)
        host.bin_dir.parent.mkdir()
        host.bin_dir.symlink_to(host.home / "bin")
    else:
        host.bin_dir.mkdir(parents=True)
    (host.bin_dir / "fixture-retired").write_text("stale\n", encoding="utf-8")

    run = host.run(check=True)

    assert run.rc == 0, run.failures
    assert "does not exist" not in run.reports, run.reports
    assert run.changed_by("Install the declared subagent scripts") == {
        "fixture-lib",
        "fixture-script",
    }, "each pending script must be reported"
    assert run.changed_by("Remove the absent subagent scripts") == {
        "fixture-retired"
    }, "the pending removal must be reported"
    assert {path.name for path in host.bin_dir.iterdir()} == {"fixture-retired"}, (
        "check mode must not write or remove"
    )


def test_check_mode_before_first_clone_succeeds(host: ScriptsHost) -> None:
    """A dry run succeeds when the role would still have to clone the checkout."""
    run = host.run(check=True)

    assert run.rc == 0, run.failures
    assert "subagent manifest is not read" in run.reports, run.reports
    assert not host.bin_dir.exists(), "check mode must not write"
