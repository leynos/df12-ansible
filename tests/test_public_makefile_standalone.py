"""Contract tests for the Makefile's public half (``INV-NO-SITE-TARGETS``).

The Makefile includes ``site.mk`` when it exists, and an exported tree has no
``site.mk``. These tests hold the half that travels: it declares no rule that
needs the inventory or the credentials, it names no private path, every hook
the site layer fills is empty without it, and every list a gate reads names a
file that exists. They run unchanged in the private repository and in an
exported tree, so the rehearsal proves the same statements the repository does.

Each check is a pure function over text or paths, and a planted negative
control in the same module shows that the function can fail, so a pass is not a
vacuous one.
"""

from __future__ import annotations

import re
import subprocess
import tomllib
import typing as typ
from pathlib import Path

import pytest
from makefile_report import (
    MAKEFILE,
    PUBLIC_VIEW,
    REPO_ROOT,
    SUBPROCESS_TIMEOUT,
    expanded_makefile_variable,
    makefile_report,
    target_rules,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# Targets that exist only in the site layer: they need the inventory, the vault
# password file, the private roles or an export of this repository.
SITE_ONLY_TARGETS: typ.Final = (
    "site",
    "check",
    "ansible-lint-site",
    "export-rehearsal",
)
# What the public half must never name. ``site.mk`` itself and the example
# inventory are fine, so the inventory pattern excludes the ``.example`` suffix.
FORBIDDEN_REFERENCES: typ.Final = {
    "inventory": re.compile(r"inventory\.ini(?!\.example)"),
    "vault": re.compile(r"vault", re.IGNORECASE),
    "site directory": re.compile(r"(?<![\w.-])site/"),
    "transitional package": re.compile(r"python/"),
    "private roles": re.compile(r"ansible/roles"),
    "site variables": re.compile(r"ansible/(?:group|host)_vars"),
    "site playbook": re.compile(r"ansible/(?:site|weave)\.yml"),
    "site configuration": re.compile(r"ansible/site\.cfg"),
}
# Every variable the site layer fills. Each must expand to nothing without it.
SITE_HOOKS: typ.Final = (
    "SITE_PYTHON_PATHS",
    "SITE_TYPECHECK_PATHS",
    "SITE_INTERROGATE_PATHS",
    "SITE_MARKDOWN_PATHS",
    "SITE_MOLECULE_SCENARIO_TARGETS",
    "SITE_TYPECHECK_PREREQUISITES",
    "SITE_TEST_PREREQUISITES",
)
# Lists that name files, which the standalone view must find in the tree.
PATH_LISTS: typ.Final = ("PYTHON_PATHS", "PYLINT_TARGETS", "INTERROGATE_PATHS")
GATE_TARGETS: typ.Final = (
    "ansible-lint",
    "check-fmt",
    "fmt",
    "interrogate",
    "lint",
    "markdownlint",
    "test",
    "typecheck",
)
SCENARIO_ROLE_PATH: typ.Final = re.compile(
    r"ansible/ansible_collections/df12/[a-z_]+/roles/[a-z_]+"
)


def forbidden_references(text: str) -> dict[str, list[str]]:
    """Return each forbidden reference class with the lines that carry it.

    Parameters
    ----------
    text : str
        The Makefile text to read.

    Returns
    -------
    dict[str, list[str]]
        Class name to offending lines; empty when the text is clean.
    """
    found: dict[str, list[str]] = {}
    for label, pattern in FORBIDDEN_REFERENCES.items():
        lines = [line for line in text.splitlines() if pattern.search(line)]
        if lines:
            found[label] = lines
    return found


def missing_paths(paths: cabc.Iterable[str], base: Path) -> list[str]:
    """Return the entries that name nothing under *base*.

    Parameters
    ----------
    paths : Iterable[str]
        Repository-relative paths or globs, as a gate receives them.
    base : Path
        The tree to look in.

    Returns
    -------
    list[str]
        The missing entries, in order.
    """
    return [
        path for path in paths if not (base / path).exists() and not _glob(base, path)
    ]


def _glob(base: Path, pattern: str) -> list[Path]:
    """Return what a shell glob in *pattern* matches under *base*."""
    return list(base.glob(pattern)) if any(c in pattern for c in "*?[") else []


def _public_list(name: str) -> list[str]:
    """Return a gate list as the public half alone expands it."""
    return expanded_makefile_variable(name, make_arguments=PUBLIC_VIEW).split()


def _rule_targets(text: str, tmp_path: Path) -> set[str]:
    """Return every target a Makefile text declares, as Makeutil reads it."""
    makefile = tmp_path / "Makefile"
    makefile.write_text(text, encoding="utf-8")
    report = makefile_report(makefile)
    rules = typ.cast("list[dict[str, list[str]]]", report["rules"])
    return {target for rule in rules for target in rule["targets"]}


def test_the_public_makefile_declares_no_site_target() -> None:
    """No rule of ``Makefile`` is one that needs the inventory or credentials."""
    report = makefile_report(MAKEFILE)
    declared = [name for name in SITE_ONLY_TARGETS if target_rules(report, name)]
    assert not declared, (
        f"{declared} belong in site.mk: the exported tree cannot run them"
    )


def test_the_site_target_check_detects_a_planted_rule(tmp_path: Path) -> None:
    """The rule reader finds a ``check`` rule planted in a copy of the Makefile."""
    # Prepended: the shipped file ends inside a construct that swallows a rule
    # appended after it, which would hide the planted fault from the reader.
    planted = "check:\n\ttrue\n\n" + MAKEFILE.read_text(encoding="utf-8")
    targets = _rule_targets(planted, tmp_path)
    assert "check" in targets, "a planted rule must be visible to the reader"
    assert "check" not in _rule_targets(
        MAKEFILE.read_text(encoding="utf-8"), tmp_path
    ), "the shipped Makefile must not declare it"


def test_the_public_makefile_names_no_private_path() -> None:
    """The text of ``Makefile`` holds no inventory, vault, site or private path."""
    found = forbidden_references(MAKEFILE.read_text(encoding="utf-8"))
    assert not found, f"the public Makefile must stay free of site references: {found}"


@pytest.mark.parametrize("label", sorted(FORBIDDEN_REFERENCES))
def test_each_forbidden_reference_is_detected_when_planted(label: str) -> None:
    """Every forbidden class fires on a line that carries it."""
    samples = {
        "inventory": "\tansible-playbook -i ansible/inventory.ini x.yml",
        "vault": "VAULT_PASSWORD = x",
        "site directory": "A = site/tools/x.py",
        "transitional package": "A = python/anything/src",
        "private roles": "A = ansible/roles/build_limits_host",
        "site variables": "\tfind ansible/group_vars -name x",
        "site playbook": "\tansible-lint ansible/site.yml",
        "site configuration": "ANSIBLE_CONFIG = ansible/site.cfg",
    }
    assert label in forbidden_references(samples[label]), (
        f"{label!r} must be detected, or the check passes vacuously"
    )


def test_the_example_inventory_is_not_mistaken_for_the_site_inventory() -> None:
    """The public lint target may name its example inventory."""
    assert not forbidden_references("X = examples/inventory.ini.example"), (
        "the example inventory is public and must not trip the inventory check"
    )


@pytest.mark.parametrize("hook", SITE_HOOKS)
def test_every_site_hook_is_empty_without_the_site_layer(hook: str) -> None:
    """With ``SITE_MK=`` a hook expands to nothing, so the public lists stand alone."""
    assert not expanded_makefile_variable(hook, make_arguments=PUBLIC_VIEW), (
        f"{hook} must be empty when site.mk is not included"
    )


@pytest.mark.parametrize("name", PATH_LISTS)
def test_every_public_gate_path_exists(name: str) -> None:
    """Each entry of a public path list names a file or directory in the tree."""
    paths = _public_list(name)
    assert paths, f"{name} must not be empty in the public view"
    assert not missing_paths(paths, REPO_ROOT), (
        f"{name} names paths that do not exist: {missing_paths(paths, REPO_ROOT)}"
    )


def test_a_missing_gate_path_is_detected(tmp_path: Path) -> None:
    """The existence check flags a planted entry and honours the allow-list."""
    (tmp_path / "real").mkdir()
    assert missing_paths(["real", "gone"], tmp_path) == ["gone"], (
        "an entry that names nothing must be reported"
    )
    assert not missing_paths(["real"], tmp_path), "an existing entry is not reported"


def test_every_markdown_path_of_the_public_view_exists() -> None:
    """The Markdown lint list is non-empty and every entry resolves."""
    paths = _public_list("MARKDOWN_PATHS")
    assert paths, "MARKDOWN_PATHS must not be empty in the public view"
    assert not missing_paths(paths, REPO_ROOT), (
        f"MARKDOWN_PATHS names missing files: {missing_paths(paths, REPO_ROOT)}"
    )


def test_every_scenario_role_the_makefile_names_exists() -> None:
    """Each Molecule scenario and cleanup target points at a role directory."""
    roles = sorted(set(SCENARIO_ROLE_PATH.findall(MAKEFILE.read_text("utf-8"))))
    assert roles, "the Makefile must name scenario role directories"
    assert not missing_paths(roles, REPO_ROOT), (
        f"scenario targets name missing roles: {missing_paths(roles, REPO_ROOT)}"
    )
    targets = _public_list("MOLECULE_SCENARIO_TARGETS")
    assert len(targets) == len(set(targets)) > 0, (
        "the public scenario list must be non-empty and free of duplicates"
    )


def test_the_configured_scan_roots_exist() -> None:
    """The duplication and dead-code roots exist.

    Both gates fail closed on a root that is not there, so a root that only the
    private repository has would break the exported tree. No transitional
    exception remains: the bundled sysdoctor files that once were one are gone.
    """
    config = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text("utf-8"))
    roots = [*config["tool"]["nose"]["roots"], *config["tool"]["df12_skylos"]["roots"]]
    assert roots, "the gates must scan something"
    absent = missing_paths(roots, REPO_ROOT)
    assert not absent, f"a configured scan root is missing: {absent}"


@pytest.mark.parametrize("target", GATE_TARGETS)
def test_every_gate_resolves_in_the_public_view(target: str) -> None:
    """``make --dry-run SITE_MK= <gate>`` finds a rule and every prerequisite."""
    result = subprocess.run(
        ("make", "--dry-run", "--no-print-directory", *PUBLIC_VIEW, target),
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=SUBPROCESS_TIMEOUT,
    )
    assert result.returncode == 0, (
        f"make {target} cannot run without the site layer: {result.stderr}"
    )
