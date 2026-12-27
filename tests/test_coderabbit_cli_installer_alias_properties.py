"""Property test for the CodeRabbit installer's ``cr`` alias invariant.

Every successful install must publish ``cr`` as a symlink whose relative target
is the sibling ``coderabbit`` binary, whatever spelling the operator used for
``CODERABBIT_INSTALL_DIR``. The property runs the checked-in installer as a
subprocess once per generated spelling, so it observes the real publication
path rather than a mocked one.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from coderabbit_installer_path_strategies import path_spellings
from coderabbit_installer_test_utils import (
    run_installer,
    write_default_release_fixture,
)
from hypothesis import HealthCheck, given, settings

INSTALL_DIR_FORMS = ("absolute", "relative", "owner-tilde")


@pytest.mark.parametrize("form", INSTALL_DIR_FORMS)
@given(spelling=path_spellings())
@settings(
    max_examples=10,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
def test_successful_install_publishes_the_relative_cr_alias(
    tmp_path: Path,
    form: str,
    spelling: tuple[str, tuple[str, ...]],
) -> None:
    """A successful install must publish ``cr`` pointing at the binary."""
    spelling_text = spelling[0]
    # The release fixture lives outside the directory tree that generated
    # install spellings resolve under; otherwise a spelling such as
    # ``releases/latest/VERSION`` would collide with a fixture file.
    with (
        tempfile.TemporaryDirectory(dir=tmp_path) as root_name,
        tempfile.TemporaryDirectory(dir=tmp_path) as release_name,
    ):
        root = Path(root_name)
        (root / "home").mkdir()
        release_root = Path(release_name) / "releases"
        write_default_release_fixture(release_root)
        # Join with plain text so repeated and trailing separators reach the
        # installer; a Path join would normalise them away before it runs.
        install_value = {
            "absolute": f"{root}/{spelling_text}",
            "relative": spelling_text,
            "owner-tilde": f"~/{spelling_text}",
        }[form]
        expected_bin_dir = (
            root / "home" / spelling_text
            if form == "owner-tilde"
            else root / spelling_text
        ).resolve()

        result = run_installer(
            root,
            release_root,
            {"CODERABBIT_INSTALL_DIR": install_value},
        )

        binary = expected_bin_dir / "coderabbit"
        alias = expected_bin_dir / "cr"
        assert result.returncode == 0, result.stdout + result.stderr
        assert binary.is_file(), (
            f"{form} install directory {install_value!r} must receive the binary"
        )
        assert not binary.is_symlink(), "the installed binary must be a regular file"
        assert alias.is_symlink(), "a successful install must publish the cr symlink"
        assert alias.readlink() == Path("coderabbit"), (
            "the cr alias must keep a relative sibling target"
        )
        assert alias.resolve() == (expected_bin_dir / "coderabbit").resolve(), (
            "the cr alias must resolve to the binary in the resolved install "
            f"directory for {install_value!r}"
        )
