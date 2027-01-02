"""Contract tests for the system role's journald public surface and template."""

from __future__ import annotations

import typing as typ
from pathlib import Path

import jinja2
import pytest
import yaml
from test_yaml_task_utils import load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
DEFAULTS = ROLE_DIR / "defaults/main.yml"
SPECS = ROLE_DIR / "meta/argument_specs.yml"
VARS = ROLE_DIR / "vars/main.yml"
MAIN_TASKS = ROLE_DIR / "tasks/main.yml"
TEMPLATE = ROLE_DIR / "templates/60-dev-env-retention.conf.j2"

EXPECTED_INTERNAL_VARS = {
    "system_journald_dropin_directory": "/etc/systemd/journald.conf.d",
    "system_journald_dropin_name": "60-dev-env-retention.conf",
    "system_journald_dropin_owner": "root",
    "system_journald_dropin_group": "root",
    "system_journald_retry_marker": (
        "{{ system_journald_dropin_directory }}/.60-dev-env-retention.restart-pending"
    ),
    "system_journald_restart_stamp": (
        "{{ system_journald_dropin_directory }}/.60-dev-env-retention.last-restart"
    ),
}


def _options() -> dict[str, dict[str, object]]:
    """Return the system role's declared argument options."""
    specs = yaml.safe_load(SPECS.read_text(encoding="utf-8"))
    return typ.cast(
        "dict[str, dict[str, object]]",
        specs["argument_specs"]["main"]["options"],
    )


def test_system_role_includes_journald_retention_first() -> None:
    """The retention gate runs before repairs that are cheap to repeat."""
    tasks = load_yaml_tasks(MAIN_TASKS)
    # Only the read-only module preflight may come before it.
    assert tasks[0].get("ansible.builtin.include_tasks") == (
        "rootless_kind_preflight.yml"
    ), tasks[0]
    include = tasks[1]
    assert include.get("name") == "Configure journald retention", (
        "the journald tasks must be the first thing the role does"
    )
    assert include.get("ansible.builtin.include_tasks") == "journald.yml", (
        "the include must select the journald task file"
    )


def test_journald_defaults_match_their_argument_specs() -> None:
    """Every public value is declared once, with the same type and default."""
    defaults = yaml.safe_load(DEFAULTS.read_text(encoding="utf-8"))
    options = _options()
    expected = {
        "system_journald_max_use": ("str", "32G"),
        "system_journald_keep_free": ("str", "100G"),
        "system_journald_max_file_size": ("str", "1G"),
        "system_journald_max_files": ("int", 100),
        "system_journald_apply": ("bool", True),
    }
    for name, (option_type, default) in expected.items():
        assert defaults[name] == default, f"{name} must default to {default!r}"
        assert options[name]["type"] == option_type, f"{name} has the wrong type"
        assert options[name]["default"] == default, (
            f"{name} must declare the same default in the argument spec"
        )
    apply_docs = " ".join(
        typ.cast("list[str]", options["system_journald_apply"]["description"])
    )
    assert "Check mode never restarts" in apply_docs, (
        "the spec must document the check-mode behaviour"
    )


def test_journald_internal_paths_are_overridable_vars() -> None:
    """Tests redirect the managed path and ownership through extra vars."""
    variables = yaml.safe_load(VARS.read_text(encoding="utf-8"))
    # The flush recovery timer's locations are checked beside its other tests, and
    # the vars file also holds the PSI handling's internal values; this test owns
    # only the other journald ones.
    journald_variables = {
        name: value
        for name, value in variables.items()
        if name.startswith("system_journald_")
        and not name.startswith("system_journald_flush_")
    }
    assert journald_variables == EXPECTED_INTERNAL_VARS, (
        "the internal paths and ownership must stay in vars, not defaults"
    )
    defaults = yaml.safe_load(DEFAULTS.read_text(encoding="utf-8"))
    assert set(variables).isdisjoint(defaults), (
        "no internal location may become part of the public defaults"
    )


@pytest.mark.parametrize(
    ("max_use", "keep_free", "max_file_size", "max_files"),
    [
        ("32G", "100G", "1G", 100),
        ("16G", "50G", "512M", 200),
    ],
)
def test_journald_template_renders_the_exact_section(
    max_use: str, keep_free: str, max_file_size: str, max_files: int
) -> None:
    """The drop-in holds the four managed directives and nothing else."""
    template = jinja2.Template(
        TEMPLATE.read_text(encoding="utf-8"), keep_trailing_newline=True
    )
    rendered = template.render(
        system_journald_max_use=max_use,
        system_journald_keep_free=keep_free,
        system_journald_max_file_size=max_file_size,
        system_journald_max_files=max_files,
    )
    expected_lines = [
        (
            "# Managed by the dev-env-rocky system role; change the role "
            "variables instead."
        ),
        "[Journal]",
        f"SystemMaxUse={max_use}",
        f"SystemKeepFree={keep_free}",
        f"SystemMaxFileSize={max_file_size}",
        f"SystemMaxFiles={max_files}",
    ]
    assert rendered.splitlines() == expected_lines, (
        "the managed section must contain exactly the four retention limits"
    )


def test_journald_leaves_storage_and_compression_alone() -> None:
    """Only the retention limits are managed; storage and compression stay."""
    texts = (
        (ROLE_DIR / "tasks/journald_validate.yml").read_text(encoding="utf-8"),
        TEMPLATE.read_text(encoding="utf-8"),
    )
    for setting in ("Storage=", "Compress=", "RuntimeMaxUse=", "MaxRetentionSec="):
        assert not any(setting in text for text in texts), (
            f"the role must not set {setting}; that is an operator decision"
        )
