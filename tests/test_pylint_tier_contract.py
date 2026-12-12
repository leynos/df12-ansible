"""Contract tests for the Pylint lint tier.

The PyPy and DF12 tiers run Pylint with separate configurations. Contract
checks hold their interpreter and message policy, including the shared
400-line module ceiling, so a configuration change cannot silently stop
checking the source. The parse-error probe also ensures that a module the
configured interpreter cannot parse fails lint instead of being skipped.
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
MAKEFILE_PATH = _REPO_ROOT / "Makefile"
CONFIG_PATH = _REPO_ROOT / "pylintrc.toml"
_PYLINT_TIERS = (
    pytest.param("pylintrc.toml", "PYLINT", id="pypy"),
    pytest.param("pylintrc-df12.toml", "DF12_PYLINT", id="df12"),
)
_PYLINT_RCFILES = (
    pytest.param("pylintrc.toml", id="pypy"),
    pytest.param("pylintrc-df12.toml", id="df12"),
)

_PROBE_TARGET: str = "jm5-pylint-probe"


def _makefile_variable(name: str) -> str:
    """Return the value assigned to a Makefile variable.

    Parameters
    ----------
    name : str
        The variable name, assigned with ``=`` or ``?=``.

    Returns
    -------
    str
        The assigned value with surrounding whitespace removed.
    """
    # Join backslash continuations so a multi-line assignment reads whole.
    text = MAKEFILE_PATH.read_text(encoding="utf-8").replace("\\\n", " ")
    match = re.search(rf"^{re.escape(name)}\s*\??=\s*(.+)$", text, flags=re.MULTILINE)
    assert match is not None, f"{name} is not defined in the Makefile"
    return match.group(1).strip()


def test_pylint_tier_pins_the_interpreter() -> None:
    """The tier must name the interpreter whose grammar it parses with."""
    assert _makefile_variable("PYLINT_PYTHON") == "pypy@3.12", (
        "PYLINT_PYTHON must stay pypy@3.12: bare pypy follows uv's next release"
    )


def test_pylint_tier_runs_the_pinned_release_on_managed_python() -> None:
    """The tier must run the pinned Pylint on a uv-managed interpreter."""
    assert _makefile_variable("PYLINT_VERSION") == "4.0.9", (
        "PYLINT_VERSION must pin the reviewed Pylint release exactly"
    )
    command = _makefile_variable("PYLINT")
    for fragment in (
        "tool run --managed-python --python $(PYLINT_PYTHON)",
        "--from 'pylint==$(PYLINT_VERSION)' pylint",
    ):
        assert fragment in command, f"PYLINT must contain {fragment!r}: {command}"


def test_pylint_reports_unparsable_modules() -> None:
    """The Pylint policy must not disable `syntax-error`."""
    config = tomllib.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    disabled = config["tool"]["pylint"]["messages control"]["disable"]
    assert "syntax-error" not in disabled, (
        "pylintrc.toml must not disable syntax-error: a module the interpreter "
        f"cannot parse would then be skipped silently; disable={disabled!r}"
    )


def _disabled_messages(value: object) -> set[str]:
    """Collect message names from every nested Pylint disable list."""
    disabled: set[str] = set()
    match value:
        case dict():
            for key, nested in value.items():
                match key, nested:
                    case "disable", list():
                        disabled.update(
                            name.strip()
                            for item in nested
                            if isinstance(item, str)
                            for name in item.split(",")
                            if name.strip()
                        )
                    case "disable", str():
                        disabled.update(
                            item.strip() for item in nested.split(",") if item.strip()
                        )
                    case _:
                        disabled.update(_disabled_messages(nested))
        case list():
            for nested in value:
                disabled.update(_disabled_messages(nested))
    return disabled


def test_disabled_messages_splits_comma_separated_strings() -> None:
    """The config guard must recognize the string form of Pylint disable."""
    config = {
        "tool": {"pylint": {"messages control": {"disable": "too-many-lines,C0302"}}}
    }
    assert _disabled_messages(config) == {"too-many-lines", "C0302"}, (
        "comma-separated disable entries must be split and trimmed"
    )


def test_disabled_messages_splits_comma_separated_list_entries() -> None:
    """The config guard must normalize comma-separated TOML list entries."""
    config = tomllib.loads(
        '[tool.pylint."messages control"]\n'
        'disable = [" too-many-lines, C0302 ", "R0912"]\n'
    )
    assert _disabled_messages(config) == {"too-many-lines", "C0302", "R0912"}, (
        "comma-separated disable list entries must be split and trimmed"
    )


@pytest.mark.parametrize("rcfile_name", _PYLINT_RCFILES)
def test_pylint_tier_enforces_the_module_line_ceiling(
    rcfile_name: str,
) -> None:
    """Both Pylint tiers explicitly enable the shared 400-line ceiling."""
    config_path = _REPO_ROOT / rcfile_name
    config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    pylint_config = config["tool"]["pylint"]
    message_control = pylint_config["messages control"]

    assert pylint_config["main"]["max-module-lines"] == 400, (
        f"{rcfile_name} must retain the 400-line module ceiling"
    )
    assert "too-many-lines" in message_control.get("enable", []), (
        f"{rcfile_name} must explicitly enable too-many-lines"
    )
    disabled = _disabled_messages(pylint_config)
    assert not {"too-many-lines", "C0302"}.intersection(disabled), (
        f"{rcfile_name} must not disable the module-line check: {disabled!r}"
    )


def _module_with_lines(line_count: int) -> str:
    """Build clean Python source with one substantive statement per code line."""
    lines = ['"""A clean module."""', "", "VALUE = 1"]
    lines.extend(
        f"VALUE_{index:03} = {index}" for index in range(line_count - len(lines))
    )
    return "\n".join(lines) + "\n"


def _make_quoted(path: Path) -> str:
    """Quote a path for a shell word inside a Make recipe.

    Parameters
    ----------
    path : Path
        The path to quote.

    Returns
    -------
    str
        The shell-quoted path with each ``$`` doubled, so Make passes it to
        the shell as one literal word.
    """
    return shlex.quote(str(path)).replace("$", "$$")


def _run_configured_pylint(
    target: Path,
    *,
    rcfile_name: str = "pylintrc.toml",
    pylint_variable: str = "PYLINT",
) -> subprocess.CompletedProcess[str]:
    """Run one configured Pylint tier over one module.

    Parameters
    ----------
    target : Path
        The module to lint.
    rcfile_name : str
        Pylint configuration file relative to the repository root.
    pylint_variable : str
        Makefile variable naming the Pylint command for the tier.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The finished Make process, with output captured.
    """
    make = shutil.which("make")
    assert make is not None, "make must be on PATH"
    return subprocess.run(
        [
            make,
            "--no-print-directory",
            "-s",
            "-C",
            str(_REPO_ROOT),
            "--eval",
            f"{_PROBE_TARGET}: ; $({pylint_variable}) --rcfile={rcfile_name} {_make_quoted(target)}",
            _PROBE_TARGET,
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )


@pytest.mark.skipif(
    shutil.which("uv") is None or shutil.which("make") is None,
    reason="the end-to-end check needs make and uv",
)
def test_configured_pylint_fails_on_an_unparsable_module(tmp_path: Path) -> None:
    """The configured tier must fail on a parse error and pass a clean module.

    This drives the real `$(PYLINT)` command, so it catches a disabled
    `syntax-error` wherever it is configured, not only in the file the
    contract above reads.
    """
    broken = tmp_path / "broken_module.py"
    broken.write_text("def broken(\n    return 1\n", encoding="utf-8")
    clean = tmp_path / "clean_module.py"
    clean.write_text('"""A clean module."""\n\nVALUE = 1\n', encoding="utf-8")

    failed = _run_configured_pylint(broken)
    passed = _run_configured_pylint(clean)

    assert failed.returncode != 0, (
        f"a module Pylint cannot parse must fail the tier: {failed.stdout}"
    )
    assert "syntax-error" in failed.stdout, (
        f"the failure must be the parse error: {failed.stdout}{failed.stderr}"
    )
    assert passed.returncode == 0, (
        f"a clean module must pass the tier: {passed.stdout}{passed.stderr}"
    )


@pytest.mark.skipif(
    shutil.which("uv") is None or shutil.which("make") is None,
    reason="the end-to-end check needs make and uv",
)
@pytest.mark.parametrize(("rcfile_name", "pylint_variable"), _PYLINT_TIERS)
def test_configured_pylint_enforces_the_400_line_boundary(
    tmp_path: Path,
    rcfile_name: str,
    pylint_variable: str,
) -> None:
    """Each real Pylint tier accepts 400 lines and rejects 401 in tests/."""
    test_root = tmp_path / "tests"
    test_root.mkdir()
    at_limit = test_root / "test_module_at_limit.py"
    over_limit = test_root / "test_module_over_limit.py"
    at_limit.write_text(_module_with_lines(400), encoding="utf-8")
    over_limit.write_text(_module_with_lines(401), encoding="utf-8")

    assert len(at_limit.read_text(encoding="utf-8").splitlines()) == 400, (
        "the at-limit fixture must contain exactly 400 physical lines"
    )
    assert len(over_limit.read_text(encoding="utf-8").splitlines()) == 401, (
        "the over-limit fixture must contain exactly 401 physical lines"
    )

    passed = _run_configured_pylint(
        at_limit,
        rcfile_name=rcfile_name,
        pylint_variable=pylint_variable,
    )
    assert passed.returncode == 0, (
        f"the {rcfile_name} tier must accept 400 lines: {passed.stdout}{passed.stderr}"
    )

    failed = _run_configured_pylint(
        over_limit,
        rcfile_name=rcfile_name,
        pylint_variable=pylint_variable,
    )
    output = f"{failed.stdout}{failed.stderr}"
    assert failed.returncode != 0, (
        f"the {rcfile_name} tier must reject 401 lines: {output}"
    )
    assert "C0302" in output or "too-many-lines" in output, (
        f"the failure must identify the module-line ceiling: {output}"
    )
