"""Protect uv cache placement when a Make recipe changes directory.

Every Molecule scenario and cleanup recipe changes into a role directory before
running a uv-driven command. Because ``UV_ENV`` holds absolute paths, the cache
and tool store stay at the repository root; a relative path would create one
inside the role, where it hides from Git behind uv's own nested ``.gitignore``
and is then walked by Interrogate, which reads no ``.gitignore`` at all.
"""

from __future__ import annotations

import json
import subprocess
import sys
import typing as typ
from pathlib import Path

import pytest
from coderabbit_cli_test_utils import MAKEFILE, REPO_ROOT
from makefile_report import expanded_makefile_variable

# Every recipe that changes directory before invoking a uv-driven command. Both
# lists come from the Makefile, which derives the cleanup targets from the
# scenario targets, so a new scenario is covered without naming it here.
DIRECTORY_CHANGING_TARGETS: typ.Final = tuple(
    expanded_makefile_variable("MOLECULE_SCENARIO_TARGETS").split()
    + expanded_makefile_variable("MOLECULE_CLEANUP_TARGETS").split()
)


def _write_recorder(path: Path) -> Path:
    """Write a uv stand-in that reports its directory and uv storage.

    Parameters
    ----------
    path:
        Location for the executable script.

    Returns
    -------
    Path
        The executable recorder, ready to pass as ``UV=``.
    """
    path.write_text(
        f"#!{sys.executable}\n"
        "import json, os\n"
        "print(json.dumps({\n"
        "    'cwd': os.getcwd(),\n"
        "    'UV_CACHE_DIR': os.environ['UV_CACHE_DIR'],\n"
        "    'UV_TOOL_DIR': os.environ['UV_TOOL_DIR'],\n"
        "}))\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


def _run_target(target: str, recorder: Path) -> list[dict[str, str]]:
    """Run one Make target with the recorder standing in for uv.

    ``MOLECULE`` is rewritten to the Podman runner, whose own uv invocation is
    the recorder, so no container is started and every command the recipe meant
    for uv becomes a recorded call.

    Parameters
    ----------
    target:
        The Make target to run.
    recorder:
        The executable written by :func:`_write_recorder`.

    Returns
    -------
    list[dict[str, str]]
        One record per uv invocation, in the order the recipe made them.
    """
    result = subprocess.run(
        [
            "make",
            "--silent",
            "--file",
            str(MAKEFILE),
            target,
            f"UV={recorder}",
            "MOLECULE=$(MOLECULE_PODMAN_RUN)",
            "MOLECULE_INSTANCE_SUFFIX=uv-storage-contract",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"{target} failed: {result.stderr}"
    return [
        typ.cast("dict[str, str]", json.loads(line))
        for line in result.stdout.splitlines()
        if line.strip()
    ]


@pytest.mark.parametrize("target", DIRECTORY_CHANGING_TARGETS)
def test_recipe_keeps_uv_storage_at_the_repository_root(
    tmp_path: Path, target: str
) -> None:
    """A directory change must reuse root storage rather than create a cache.

    The recipe is exercised for real, but with the recorder in uv's place, so
    the assertion is about the environment each uv-driven command receives and
    the directory it receives it in. No container starts. The live tree is
    deliberately not inspected: a checkout that ran an earlier role test may
    still hold a cache beside the role, and this contract is about the paths a
    recipe passes on, not about leftovers it cannot have created.
    """
    invocations = _run_target(target, _write_recorder(tmp_path / "uv-recorder"))

    assert invocations, f"{target} must run at least one uv command"
    entered = {Path(invocation["cwd"]) for invocation in invocations}
    assert entered - {REPO_ROOT}, f"{target} must change into a role directory"
    for invocation in invocations:
        assert invocation["UV_CACHE_DIR"] == str(REPO_ROOT / ".uv-cache"), (
            f"{target} must reuse the repository dependency cache, got "
            f"{invocation['UV_CACHE_DIR']!r}"
        )
        assert invocation["UV_TOOL_DIR"] == str(REPO_ROOT / ".uv-tools"), (
            f"{target} must reuse the repository tool store, got "
            f"{invocation['UV_TOOL_DIR']!r}"
        )
