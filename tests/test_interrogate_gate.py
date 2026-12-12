"""Behavioural tests for the ``make interrogate`` docstring-coverage gate.

Interrogate rounds the coverage percentage to the precision of ``fail-under``
before comparing, so at 100 a single undocumented definition in a large tree
still reports ``RESULT: PASSED``. The ``interrogate`` target therefore also
fails on any ``MISSED`` row in the detailed report.

The decision tests run the real recipe with a stand-in ``INTERROGATE`` command
that replays a chosen report and exit status, so they exercise the gate's
response without a network fetch. The scope tests run the pinned release over a
temporary tree, because only a real traversal shows which files the configured
exclusions actually drop.
"""

import os
import subprocess
import typing as typ
from pathlib import Path

import pytest
from makefile_report import REPO_ROOT, SUBPROCESS_TIMEOUT

PASSING_REPORT: typ.Final = """\
| TOTAL            |         3735 |           0 |         3735 |        100.0% |
--------------- RESULT: PASSED (minimum: 100.0%, actual: 100.0%) ---------------
"""
# The shape Interrogate 1.7.0 prints for one gap among 20,001 definitions: the
# rounded percentage passes while the detailed report names the gap.
ROUNDED_AWAY_REPORT: typ.Final = """\
| undocumented (L60003)                        |                        MISSED |
| TOTAL            |        20002 |           1 |        20001 |        100.0% |
--------------- RESULT: PASSED (minimum: 100.0%, actual: 100.0%) ---------------
"""
FAILING_REPORT: typ.Final = """\
| bad (L1)                                  |                           MISSED |
---------------- RESULT: FAILED (minimum: 100.0%, actual: 50.0%) ---------------
"""
MISSED_DIAGNOSTIC: typ.Final = "undocumented definitions remain"
# A real traversal fetches the pinned release on a cold tool store, so it gets
# a wider bound than the in-repository subprocess calls.
REAL_GATE_TIMEOUT: typ.Final = 300
# The gate's uv storage, redirected to the repository root so the fixture tree
# is the only thing created and scanned.
UV_STORAGE_ENV: typ.Final = (
    "PYO3_USE_ABI3_FORWARD_COMPATIBILITY=1 "
    f"UV_CACHE_DIR={REPO_ROOT / '.uv-cache'} "
    f"UV_TOOL_DIR={REPO_ROOT / '.uv-tools'}"
)
DOCUMENTED_MODULE: typ.Final = '''"""A documented first-party role module."""


def documented() -> None:
    """Do nothing, with a docstring."""
'''
UNDOCUMENTED_MODULE: typ.Final = """def undocumented() -> None:
    pass
"""


def _run_gate(
    tmp_path: Path, *, report: str, exit_status: int
) -> subprocess.CompletedProcess[str]:
    """Run ``make interrogate`` against a command that replays ``report``."""
    report_path = tmp_path / "report.txt"
    report_path.write_text(report, encoding="utf-8")
    command_path = tmp_path / "fake-interrogate"
    command_path.write_text(
        f"#!/bin/sh\ncat '{report_path}'\nexit {exit_status}\n",
        encoding="utf-8",
    )
    command_path.chmod(0o755)
    return subprocess.run(
        ("make", "--no-print-directory", f"INTERROGATE={command_path}", "interrogate"),
        check=False,
        capture_output=True,
        cwd=REPO_ROOT,
        env=os.environ.copy(),
        text=True,
        timeout=SUBPROCESS_TIMEOUT,
    )


def test_gate_passes_a_complete_report(tmp_path: Path) -> None:
    """A report with no gaps passes and is echoed for the reader."""
    result = _run_gate(tmp_path, report=PASSING_REPORT, exit_status=0)

    assert result.returncode == 0, result.stderr
    assert "RESULT: PASSED" in result.stdout, (
        f"the gate must print Interrogate's report, got {result.stdout!r}"
    )


def test_gate_rejects_a_gap_the_percentage_rounds_away(tmp_path: Path) -> None:
    """A MISSED row fails the gate even when Interrogate itself passes."""
    result = _run_gate(tmp_path, report=ROUNDED_AWAY_REPORT, exit_status=0)

    assert result.returncode != 0, "a MISSED row must fail make interrogate"
    assert "undocumented (L60003)" in result.stdout, (
        "the gate must print the report that names the gap"
    )
    assert MISSED_DIAGNOSTIC in result.stderr, (
        f"the gate must explain the failure, got {result.stderr!r}"
    )


@pytest.mark.parametrize(
    ("report", "exit_status"),
    [
        pytest.param(FAILING_REPORT, 1, id="threshold-failure"),
        pytest.param("", 2, id="usage-error"),
    ],
)
def test_gate_propagates_interrogate_failures(
    tmp_path: Path, report: str, exit_status: int
) -> None:
    """Interrogate's own failure fails the gate before the MISSED scan."""
    result = _run_gate(tmp_path, report=report, exit_status=exit_status)

    assert result.returncode != 0, "an Interrogate failure must fail the gate"
    assert MISSED_DIAGNOSTIC not in result.stderr, (
        "Interrogate's own failure must not be reported as a rounded-away gap"
    )


def _write_module(path: Path, source: str) -> None:
    """Write ``source`` to ``path``, creating its parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")


def _build_ansible_tree(root: Path) -> None:
    """Write a documented role module and undocumented uv storage near it.

    The caches sit at role depth and at collection-role depth, matching the two
    places a role recipe that changes directory used to create them.
    """
    ansible = root / "ansible"
    _write_module(
        ansible / "roles/example_role/library/example_module.py", DOCUMENTED_MODULE
    )
    _write_module(
        ansible / "roles/example_role/.uv-cache/archive/abc/vendored.py",
        UNDOCUMENTED_MODULE,
    )
    _write_module(
        ansible / "roles/example_role/.uv-tools/tools/abc/tool.py",
        UNDOCUMENTED_MODULE,
    )
    _write_module(
        ansible
        / "ansible_collections/acme/tools/roles/collection_role/.uv-cache/ghi/vendored.py",
        UNDOCUMENTED_MODULE,
    )
    _write_module(
        ansible
        / "ansible_collections/acme/tools/roles/collection_role/.uv-tools/jkl/tool.py",
        UNDOCUMENTED_MODULE,
    )


def _documented_module(function_count: int) -> str:
    """Return a module of ``function_count`` documented functions.

    Interrogate rounds coverage to the precision of ``fail-under``; the
    configuration states it as ``100.0``, so two undocumented definitions among
    five thousand still read 100.0%. A tree this size keeps Interrogate's own
    threshold green and leaves the gate's MISSED-row scan to reject it.
    """
    functions = "\n\n".join(
        f'def documented_{index}() -> None:\n    """Do nothing."""'
        for index in range(function_count)
    )
    return f'"""A documented first-party role module."""\n\n\n{functions}\n'


def _run_real_gate(root: Path, paths: str) -> subprocess.CompletedProcess[str]:
    """Run ``make interrogate`` over ``paths`` from ``root``.

    The repository's own Makefile and ``[tool.interrogate]`` are used, and only
    the scan root and uv storage are redirected, so the test exercises the real
    pinned release rather than a stand-in command.
    """
    return subprocess.run(
        (
            "make",
            "--no-print-directory",
            "--file",
            str(REPO_ROOT / "Makefile"),
            "interrogate",
            f"INTERROGATE_PATHS={paths}",
            f"UV_ENV={UV_STORAGE_ENV}",
        ),
        check=False,
        capture_output=True,
        cwd=root,
        env=os.environ.copy(),
        text=True,
        timeout=REAL_GATE_TIMEOUT,
    )


def test_gate_ignores_nested_uv_storage(tmp_path: Path) -> None:
    """Vendored packages in nested uv storage do not reach the count.

    The same tree without the exclusion reports ten definitions, eight of them
    undocumented, and fails at 20.0%, which is the shape the reported bug took.
    With the reviewed exclusion the only first-party module is documented, so
    the gate passes.
    """
    _build_ansible_tree(tmp_path)

    result = _run_real_gate(tmp_path, "ansible")

    assert result.returncode == 0, result.stderr
    assert "RESULT: PASSED" in result.stdout, (
        f"the gate must ignore nested uv storage, got {result.stdout!r}"
    )


def test_gate_still_counts_a_first_party_cache_lookalike(tmp_path: Path) -> None:
    """A directory whose name merely starts with the cache name stays in scope.

    ``.uv-cache-other`` is not uv storage, so an undocumented module there must
    still be counted. The documented module is large enough that its two
    undocumented definitions round the percentage to 100.0%, so Interrogate
    itself passes and the gate's own MISSED-row scan is what rejects the tree.
    A broader pattern such as ``*.uv-cache*`` would have hidden the module and
    passed.
    """
    _write_module(
        tmp_path / "ansible/roles/example_role/library/documented.py",
        _documented_module(function_count=5000),
    )
    _write_module(
        tmp_path / "ansible/roles/example_role/.uv-cache-other/library/lookalike.py",
        UNDOCUMENTED_MODULE,
    )

    result = _run_real_gate(tmp_path, "ansible")

    assert result.returncode != 0, "a first-party undocumented module must fail"
    assert ".uv-cache-other" in result.stdout, (
        f"the report must name the offending module, got {result.stdout!r}"
    )
    assert MISSED_DIAGNOSTIC in result.stderr, (
        f"the gate must explain the failure, got {result.stderr!r}"
    )


def test_gate_ignores_nested_uv_storage_under_an_absolute_root(
    tmp_path: Path,
) -> None:
    """The exclusion holds when the scan root is spelled absolutely.

    Interrogate matches with ``fnmatch``, where ``*`` also crosses separators,
    so the leading ``*/`` matches an absolute path's leading components too.
    The one form left unmatched is a relative path whose first component is
    ``.uv-cache``, which no ``INTERROGATE_PATHS`` root is.
    """
    _build_ansible_tree(tmp_path)

    result = _run_real_gate(tmp_path, str(tmp_path / "ansible"))

    assert result.returncode == 0, result.stderr
    assert "RESULT: PASSED" in result.stdout, (
        f"the exclusion must hold for an absolute root, got {result.stdout!r}"
    )
