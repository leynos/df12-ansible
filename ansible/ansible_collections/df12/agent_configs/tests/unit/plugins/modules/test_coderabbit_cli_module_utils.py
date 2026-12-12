"""Shared argument fixtures for CodeRabbit CLI module tests.

The success-path tests in ``test_coderabbit_cli`` and the failure-path tests in
``test_coderabbit_cli_failures`` exercise the same module contract, so they
build their arguments from one place. Keeping the fixture here also keeps each
test module within the repository's module-line ceiling.

Examples
--------
>>> args = module_args(Path("/tmp/pytest-code"))  # doctest: +SKIP
>>> args["install_dir"]  # doctest: +SKIP
'/tmp/pytest-code/home/.local/bin'
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path


def module_args(tmp_path: Path) -> dict[str, object]:
    """Return valid CodeRabbit module arguments rooted in *tmp_path*.

    Parameters
    ----------
    tmp_path : Path
        Temporary directory the managed paths are derived from.

    Returns
    -------
    dict[str, object]
        Module arguments naming a home directory, an install directory inside
        it, and a local release URL.
    """
    return {
        "home_dir": str(tmp_path / "home"),
        "install_dir": str(tmp_path / "home/.local/bin"),
        "download_url": (tmp_path / "releases").as_uri(),
    }
