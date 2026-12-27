"""Every pytest root runs its property tests under the suite's profile.

The profile removes the two Hypothesis checks that read the wall clock: the
per-example deadline and ``HealthCheck.too_slow``. Each root's ``conftest.py``
registers and loads it, because a root can be run by itself, and a collection's
root must work for somebody who has only the collection. These tests take the
roots from the ``make test`` recipe, so a new root without the registration
fails here.
"""

import ast
import datetime as dt
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.errors import FailedHealthCheck
from makefile_report import recipe_pytest_paths

REPO_ROOT = Path(__file__).resolve().parents[1]
# Documented as run by hand, outside ``make test``.
UV_TOOLS_ROOT = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/uv_tools"
    "/molecule/rocky10/tests"
)


def _python_files(root: Path) -> list[Path]:
    """Return a root's Python files; a root may be a single file."""
    return [root] if root.is_file() else list(root.rglob("*.py"))


def _holds_tests(root: Path) -> bool:
    """Report whether pytest would collect test modules from a root.

    A directory of doctests alone is not asked for the profile: it holds no
    test module, so it has no property test.
    """
    return root.is_file() or any(
        path.name.startswith("test_") or path.stem.endswith("_test")
        for path in _python_files(root)
    )


ROOTS = [
    path
    for path in recipe_pytest_paths(REPO_ROOT / "Makefile", "test")
    if _holds_tests(path)
] + [UV_TOOLS_ROOT]

# Reports what the root's own configuration loaded, without collecting a test. It
# is imported before any conftest.py, so it first puts in force a profile that
# suppresses a check of its own: the root must keep that one and add too_slow.
PROBE = """\
from hypothesis import HealthCheck, settings

settings.register_profile(
    "probe-host",
    suppress_health_check={
        *settings().suppress_health_check,
        HealthCheck.filter_too_much,
    },
)
settings.load_profile("probe-host")
BEFORE = set(settings().suppress_health_check)


def pytest_collection_finish(session):
    name = settings.get_current_profile_name()
    now = set(settings.default.suppress_health_check)
    print(
        f"hypothesis profile={name} deadline={settings.default.deadline} "
        f"added_only_too_slow={now == BEFORE | {HealthCheck.too_slow}}"
    )
"""


def test_the_roots_are_found() -> None:
    """Guard the parametrization against a recipe that it no longer reads."""
    names = {path.relative_to(REPO_ROOT).parts[0] for path in ROOTS}

    assert names >= {"ansible", "scripts", "tests"}, names
    assert len(ROOTS) >= 6, ROOTS


@pytest.mark.parametrize(
    "root", ROOTS, ids=[str(path.relative_to(REPO_ROOT)) for path in ROOTS]
)
def test_a_root_run_by_itself_loads_the_profile(root: Path, tmp_path: Path) -> None:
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

    expected = "hypothesis profile=df12-ansible deadline=None added_only_too_slow=True"
    assert expected in result.stdout, result.stdout + result.stderr


def _run_with_an_early_slow_draw(chosen: settings) -> None:
    """Run a property with an early draw that outlasts the check's one second.

    The stall is in the second draw: the first is the simplest input, which
    Hypothesis tries before it starts its health checks.
    """
    drawn: list[int] = []

    def stall(value: int) -> int:
        """Sleep once, on the second draw."""
        if len(drawn) == 1:
            time.sleep(1.1)
        drawn.append(value)
        return value

    # No database, so that a failure here is never stored and replayed.
    @settings(chosen, database=None, max_examples=10)
    @given(st.integers().map(stall))
    def holds(value: int) -> None:
        """Accept every draw; only the draws matter here."""
        assert isinstance(value, int), value

    holds()


def test_an_early_slow_draw_fails_the_default_profile() -> None:
    """Show that the stall is one which Hypothesis objects to."""
    with pytest.raises(FailedHealthCheck, match="Input generation is slow"):
        _run_with_an_early_slow_draw(settings.get_profile("default"))


@pytest.mark.parametrize(
    "deadline",
    # With no deadline the check allows 30 seconds; a test that sets a deadline
    # of its own gets the shorter limit, where only the suppression helps.
    [None, dt.timedelta(milliseconds=200)],
    ids=["no-deadline", "a-test-with-its-own-deadline"],
)
def test_an_early_slow_draw_passes_the_suite_profile(
    deadline: dt.timedelta | None,
) -> None:
    """A stall in input generation does not fail a property."""
    profile = settings.get_profile("df12-ansible")

    _run_with_an_early_slow_draw(settings(profile, deadline=deadline))


def _lists_that_drop_too_slow(source: str) -> list[int]:
    """Return the lines whose health check list does not name ``too_slow``.

    It reads the source, so it covers a list written out where it is passed, as
    every list in the suite is; a list built elsewhere is not evaluated.
    """
    return [
        node.value.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.keyword)
        and node.arg == "suppress_health_check"
        and f"HealthCheck.{HealthCheck.too_slow.name}" not in ast.unparse(node.value)
    ]


def test_the_list_check_finds_a_planted_omission() -> None:
    """A list without ``too_slow`` is reported, on one line or on several."""
    planted = """\
KEPT = settings(suppress_health_check=[HealthCheck.too_slow])
DROPPED = settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
SPREAD = settings(
    suppress_health_check=[
        HealthCheck.filter_too_much,
    ],
)
"""

    found = _lists_that_drop_too_slow(planted)

    assert found == [2, 4], f"the planted omissions are on lines 2 and 4: {found}"


def test_no_test_replaces_the_list_without_too_slow() -> None:
    """A test's own list replaces the profile's, so it must repeat ``too_slow``."""
    dropped = [
        f"{path.relative_to(REPO_ROOT)}:{line}"
        for root in ROOTS
        for path in _python_files(root)
        for line in _lists_that_drop_too_slow(path.read_text(encoding="utf-8"))
    ]

    assert not dropped, dropped
