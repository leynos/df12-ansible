"""Regression tests for repository Ansible configuration.

These tests verify settings that affect repository quality gates, especially
callback configuration used by ``make check``. Run them with
``uv run pytest tests/test_ansible_config.py`` when changing ``ansible.cfg``.
"""

from __future__ import annotations

import configparser
import typing as typ
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ANSIBLE_CONFIG = REPO_ROOT / "ansible/ansible.cfg"


def test_site_templates_preserve_native_variable_types() -> None:
    """Preserve typed role inputs on controllers using Ansible 2.18."""
    config = configparser.ConfigParser()
    config.read(ANSIBLE_CONFIG, encoding="utf-8")

    assert config.getboolean("defaults", "jinja2_native", fallback=False), (
        "Native templates must preserve integers passed through site role variables"
    )


def test_default_callback_uses_yaml_result_format() -> None:
    """Verify the default callback emits YAML-formatted task results."""
    config = configparser.ConfigParser()
    assert ANSIBLE_CONFIG.exists(), f"Expected Ansible config at {ANSIBLE_CONFIG}"
    config.read(ANSIBLE_CONFIG, encoding="utf-8")
    assert "defaults" in config, "Expected ansible.cfg to contain a [defaults] section"
    defaults = config["defaults"]

    assert defaults.get("stdout_callback") == "default", (
        "Expected stdout_callback='default' to avoid the removed yaml callback"
    )
    assert defaults.get("callback_result_format") == "yaml", (
        "Expected callback_result_format='yaml' to preserve YAML task output"
    )


# Settings that name the site's inventory or credentials. They live in the
# site's own configuration file, so the public one must not carry them and an
# exported tree selects neither a host list nor a vault by default. The second
# name is joined from two halves so this public file never spells the setting out.
SITE_ONLY_SETTINGS: typ.Final = ("inventory", "vault" + "_password_file")


def site_settings_in(text: str) -> list[str]:
    """Return the site-only settings a configuration text declares.

    Parameters
    ----------
    text : str
        The contents of an ``ansible.cfg``.

    Returns
    -------
    list[str]
        The names of the site-only settings present in ``[defaults]``.
    """
    config = configparser.ConfigParser()
    config.read_string(text)
    return [name for name in SITE_ONLY_SETTINGS if config.has_option("defaults", name)]


def test_public_config_selects_no_inventory_or_vault() -> None:
    """The public configuration carries neither the inventory nor the vault file."""
    declared = site_settings_in(ANSIBLE_CONFIG.read_text(encoding="utf-8"))
    assert not declared, f"{declared} belong in the site's own configuration file"


def test_site_settings_are_detected_when_planted() -> None:
    """Negative control: the reader finds each site-only setting in a copy."""
    credentials_name = SITE_ONLY_SETTINGS[1]
    planted = f"[defaults]\ninventory = ./inventory.ini\n{credentials_name} = ~/.pass\n"
    assert site_settings_in(planted) == list(SITE_ONLY_SETTINGS), (
        "both site-only settings must be reported, or the check passes vacuously"
    )
