"""Every pytest root runs its property tests under the suite's profile.

The profile removes Hypothesis's wall-clock deadline. Each root's
``conftest.py`` registers and loads it, because a root can be run by itself, and
a collection's root must work for somebody who has only the collection. These
tests take the roots from the ``make test`` recipe, so a new root without the
registration fails here.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from makefile_report import recipe_pytest_paths

REPO_ROOT = Path(__file__).resolve().parents[1]
# Documented as run by hand, outside ``make test``.
UV_TOOLS_ROOT = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/uv_tools"
    "/molecule/rocky10/tests"
)
ROOTS = [
    path
    for path in recipe_pytest_paths(REPO_ROOT / "Makefile", "test")
    if any(path.rglob("test_*.py"))
] + [UV_TOOLS_ROOT]

# Reports what the root's own configuration loaded, without collecting a test.
PROBE = """\
from hypothesis import settings


def pytest_collection_finish(session):
    name = settings.get_current_profile_name()
    print(f"hypothesis profile={name} deadline={settings.default.deadline}")
"""


def test_the_roots_are_found() -> None:
    """Guard the parametrization against a recipe that it no longer reads."""
    names = {path.relative_to(REPO_ROOT).parts[0] for path in ROOTS}

    assert names >= {"ansible", "scripts", "tests"}, names
    assert len(ROOTS) >= 6, ROOTS


@pytest.mark.parametrize(
    "root", ROOTS, ids=[str(path.relative_to(REPO_ROOT)) for path in ROOTS]
)
def test_a_root_run_by_itself_has_no_deadline(root: Path, tmp_path: Path) -> None:
    """A separate process shows what the root loads without the others."""
    (tmp_path / "profile_probe.py").write_text(PROBE, encoding="utf-8")
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("PYTEST_")
    }
    env["PYTHONPATH"] = os.pathsep.join([str(tmp_path), str(REPO_ROOT / "ansible")])

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "--quiet",
            "--ignore-glob=*/test_*.py",
            "-p",
            "profile_probe",
            "-p",
            "no:cacheprovider",
            str(root),
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )

    expected = "hypothesis profile=df12-ansible deadline=None"
    assert expected in result.stdout, result.stdout + result.stderr
