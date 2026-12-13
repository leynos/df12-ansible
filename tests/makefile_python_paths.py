"""The Python path scope the Makefile's lint and format targets share.

``PYTHON_PATHS`` is one Makefile variable, and the targets that consume it —
``fmt-python``, ``check-fmt``, the Ruff tier of ``lint``, and both Pylint
passes — must all receive the same list. Two contract tests check that by
running the real targets with recorder commands and comparing what arrives:
``test_makefile_fmt.py`` covers the formatters and ``test_makefile_ansible_lint.py``
covers the linters.

The expected list is the Makefile's own expansion of ``PYTHON_PATHS``, so adding
a module to the scope does not need a matching edit here. What the tests pin is
that every target receives that one expansion, and that the paths which must
never leave the scope are in it (``REQUIRED_PYTHON_PATHS``), so emptying or
shrinking the variable still fails. The expansion is read in the public view
(``SITE_MK=``), which is what an exported tree runs; the private paths that
``site.mk`` appends are pinned in ``tests/site/site_python_paths.py``.
"""

from __future__ import annotations

import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - make prints the variable.
import typing as typ
from pathlib import Path

from makefile_report import PUBLIC_VIEW

REPO_ROOT: typ.Final = Path(__file__).resolve().parents[1]

# Scope that must stay linted and formatted whatever else is added.
REQUIRED_PYTHON_PATHS: typ.Final = (
    "tests",
    "ansible/ansible_collections/df12/agent_configs/plugins/modules",
    "scripts/molecule_scenario_scheduler.py",
    "scripts/molecule_scenario_selector.py",
    "scripts/tests/test_molecule_scenario_scheduler.py",
)


def _expanded_python_paths() -> tuple[str, ...]:
    """Return the public Makefile's expansion of ``PYTHON_PATHS``.

    The tests run every target with ``SITE_MK=`` (``PUBLIC_VIEW``), so the
    expectation is the public scope; ``tests/site`` pins what ``site.mk`` adds.

    Returns
    -------
    tuple[str, ...]
    """
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv.
        [
            shutil.which("make") or "make",
            "--no-print-directory",
            "-s",
            *PUBLIC_VIEW,
            "--eval",
            "print-python-paths: ; @printf '%s\\n' $(PYTHON_PATHS)",
            "print-python-paths",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        check=True,
        text=True,
    )
    return tuple(result.stdout.split())


PYTHON_PATHS: typ.Final = _expanded_python_paths()
