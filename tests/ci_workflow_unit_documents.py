"""Controlled workflow documents for the CI reader's unit tests.

The reader's unit tests drive it with shapes this repository does not happen
to contain, so the document they parse is defined here rather than read from
``.github/workflows``. Both unit-test modules share it, and the
``workflow_directory`` fixture in ``conftest.py`` writes it to a temporary
directory.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

VALID_WORKFLOW = """
name: sample
on:
  pull_request:
  push:
    branches:
      - main
jobs:
  gate:
    runs-on: ubicloud-standard-2
    timeout-minutes: 40
    steps:
      - name: Restore
        id: cache
        uses: actions/cache/restore@55cc8345863c7cc4c66a329aec7e433d2d1c52a9
        with:
          path: .uv-cache
          key: v1
      - name: Lint
        run: make lint
      - name: Disabled
        if: false
        run: make lint
      - name: Tolerated
        continue-on-error: true
        run: make test
"""


def write_workflow(directory: Path, name: str, text: str) -> Path:
    """Write one workflow document into a directory and return its path.

    Parameters
    ----------
    directory
        The directory to write into.
    name
        The workflow file name.
    text
        The document's text.

    Returns
    -------
    Path
        The path written.
    """
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path
