"""The role reads and keeps rustup's automatic self-update mode.

The mode lives in rustup's ``settings.toml``. The role reads it as TOML, records
what the operator had so that switching leasing off can put it back, and works
on the rustup home it is told to use. These tests run the production tasks
against a stand-in rustup.
"""

from __future__ import annotations

import subprocess
import sys
import typing as typ
from pathlib import Path

import pytest
from rust_cleanup_lease_cargo_support import Home, build_home, is_shim
from rust_cleanup_role_support import ROLE
from test_yaml_task_utils import (
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)


@pytest.fixture
def home(tmp_path: Path) -> Home:
    """Return a home with rustup, a launcher and Cargo linked to rustup.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory supplied by pytest.

    Returns
    -------
    Home
        The prepared home and its harness.
    """
    return build_home(tmp_path)


def _converge(home: Home, *, leasing: bool = True) -> None:
    """Run the role and require success."""
    result = home.harness.converge(home.variables(rust_cleanup_lease_cargo=leasing))
    assert result.is_successful(), result


def _write_settings(home: Home, text: str) -> None:
    """Write rustup's settings file."""
    home.settings.parent.mkdir(parents=True, exist_ok=True)
    home.settings.write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    ("settings", "restored"),
    [
        ("auto_self_update = 'check-only'\n", "check-only"),
        ('auto_self_update = "check-only" # chosen by hand\n', "check-only"),
        ('version = "12"\n\n[overrides]\nauto_self_update = "check-only"\n', "enable"),
    ],
    ids=["single-quotes", "trailing-comment", "other-table"],
)
def test_the_mode_is_read_as_toml(home: Home, settings: str, restored: str) -> None:
    """What rustup would read is what switching off puts back.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    settings : str
        Rustup's settings file before leasing is switched on.
    restored : str
        The mode expected once leasing is off again.
    """
    _write_settings(home, settings)
    _converge(home)

    _converge(home, leasing=False)

    assert home.self_update_mode() == restored, "the wrong mode was put back"


@pytest.mark.parametrize(
    "settings",
    ["auto_self_update = check-only\n", 'auto_self_update = "sometimes"\n'],
    ids=["not-toml", "no-such-mode"],
)
def test_settings_that_cannot_be_read_stop_the_role_before_the_shim(
    home: Home, settings: str
) -> None:
    """The failure names the file and leaves Cargo and the file alone.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    settings : str
        A settings file the role cannot take a mode from.
    """
    _write_settings(home, settings)

    result = home.harness.converge(home.variables())

    assert not result.is_successful(), "the role carried on"
    output = "".join(
        log.read_text(encoding="utf-8")
        for log in (home.root.parent / "runner").rglob("stdout")
    )
    assert str(home.settings) in output, "the file is not named"
    assert not is_shim(home.cargo), "the shim was laid"
    assert home.settings.read_text(encoding="utf-8") == settings, "file changed"
    assert not (home.libexec / "auto-self-update.before").exists(), "recorded"


@pytest.mark.parametrize("chosen", ["check-only", "enable"])
def test_a_mode_chosen_while_leasing_is_the_one_put_back(
    home: Home, chosen: str
) -> None:
    """The role disables again, and remembers the operator's newer choice.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    chosen : str
        The mode the operator sets while leasing is on.
    """
    home.run_rustup("set", "auto-self-update", "disable")
    _converge(home)
    home.run_rustup("set", "auto-self-update", chosen)

    _converge(home)
    assert home.self_update_mode() == "disable", "the shim is exposed"
    _converge(home)
    _converge(home, leasing=False)

    assert home.self_update_mode() == chosen, "the newer choice was lost"


def test_a_custom_rustup_home_is_the_one_set(home: Home) -> None:
    """Builds that use another ``RUSTUP_HOME`` keep the shim when it is named.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    """
    custom = home.root / "opt/rustup-home"

    result = home.harness.converge(home.variables(rust_cleanup_rustup_home=str(custom)))
    home.run_rustup("toolchain", "install", "stable", rustup_home=custom)

    assert result.is_successful(), result
    assert is_shim(home.cargo), "rustup put its proxy back"
    assert not home.settings.exists(), "the default home was written"


@pytest.mark.parametrize(
    "path",
    ["meta/argument_specs.yml", "README.md", "../../../../../../docs/users-guide.md"],
)
def test_the_rustup_home_requirement_is_documented(path: str) -> None:
    """A reader is told that the variable must match the builds' environment.

    Parameters
    ----------
    path : str
        Document, relative to the role.
    """
    if path.endswith(".yml"):
        spec = typ.cast("dict[str, typ.Any]", load_yaml_mapping(ROLE / path))
        options = spec["argument_specs"]["main"]["options"]
        text = options["rust_cleanup_rustup_home"]["description"]
    else:
        text = (ROLE / path).resolve().read_text(encoding="utf-8")

    words = " ".join(text.split()).replace("C(RUSTUP_HOME)", "`RUSTUP_HOME`")
    assert "must equal the `RUSTUP_HOME`" in words, "the requirement is not stated"


def test_a_python_without_tomllib_is_refused_by_name(tmp_path: Path) -> None:
    """A host older than Python 3.11 is told what is needed, not shown a trace.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory, holding no settings file.
    """
    task = find_yaml_task(
        load_yaml_tasks(ROLE / "tasks/self_update.yml"),
        "Read rustup's automatic self-update mode",
    )
    argv = typ.cast("list[str]", task_module(task, "ansible.builtin.command")["argv"])
    # A None entry makes the import fail as it does before Python 3.11.
    older = f"import sys\nsys.modules['tomllib'] = None\nexec({argv[2]!r})"

    result = subprocess.run(
        [sys.executable, "-c", older, str(tmp_path / "settings.toml")],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1, result.stderr
    assert result.stderr.startswith(
        "rust_cleanup_lease_cargo needs python3 3.11 or newer"
    ), result.stderr
    assert "Traceback" not in result.stderr, result.stderr
