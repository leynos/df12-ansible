"""Test Codex MCP module result redaction at the Ansible boundary."""

from __future__ import annotations

import contextlib
import io
import json
import types
import typing as typ
from pathlib import Path

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.agent_configs.plugins.modules import codex_cli_mcp
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    set_module_args,
)

_REAL_EXIT_JSON = vars(basic.AnsibleModule)["exit_json"]
"""The unpatched ``exit_json``, captured before the ``conftest`` fixture runs.

The module package's ``conftest`` replaces ``exit_json`` for every test, and
the replacement is what makes an in-process module run assertable. Capturing
the real method at import time keeps it reachable for the one test that needs
ansible-core's redaction to actually happen.
"""

_BEARER_ENV_VAR_NAME = "INTERNAL_MCP_TOKEN"
"""The environment-variable name the bearer redaction test configures."""


def test_codex_cli_mcp_keeps_its_bearer_env_var_name_in_the_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bearer field names an env var, so the result must not redact it.

    ``bearer_token_env_var`` carries the *name* of the variable a token is read
    from, not the token itself, and the module writes that name to
    ``config.toml`` in the clear. A ``no_log`` of ``True`` therefore protects
    nothing and instead has Ansible's ``remove_values`` replace the name with
    ``VALUE_SPECIFIED_IN_NO_LOG_PARAMETER`` in the module's own return, so the
    documented ``server`` payload stops reporting the name the caller just set.

    The assertion is on the documented observable rather than on the argument
    spec, because the spec is only the mechanism. It runs through a real
    ``AnsibleModule`` so that ansible-core's own redaction is what is under
    test: the module-level conftest replaces ``exit_json``, which is the method
    that performs the substitution, so an in-process ``run_module`` call cannot
    observe it.
    """
    config_path = tmp_path / "config.toml"
    args = {
        "name": "internal-api",
        "scope": "user",
        "transport": "http",
        "url": "https://mcp.internal.example/v1",
        "bearer_token_env_var": _BEARER_ENV_VAR_NAME,
        "path": str(config_path),
    }
    monkeypatch.setattr(basic.AnsibleModule, "exit_json", _REAL_EXIT_JSON)
    payload = _exit_payload(codex_cli_mcp, args)

    assert payload["server"]["bearer_token_env_var"] == _BEARER_ENV_VAR_NAME, (
        "the module must report the configured environment variable name, not "
        f"a redaction placeholder; got {payload['server']['bearer_token_env_var']!r}"
    )
    assert f'bearer_token_env_var = "{_BEARER_ENV_VAR_NAME}"' in config_path.read_text(
        encoding="utf-8"
    ), "the environment variable name must still be written to config.toml"


def _exit_payload(
    module: types.ModuleType, args: dict[str, object]
) -> dict[str, object]:
    """Run *module* through ansible-core's real ``exit_json`` and return its result.

    ``run_module`` captures the exit payload by replacing ``exit_json``, which
    is also the method that applies ``no_log`` redaction. Tests that assert on
    what a caller actually receives therefore have to let the real method run:
    this helper serializes ``args``, invokes the module against a live
    ``AnsibleModule``, and parses the payload ansible-core printed.

    The caller restores the real ``exit_json`` first, because the package
    ``conftest`` has already patched it by the time a test body runs and the
    stub is what makes an in-process module run assertable in every other test.

    Returns
    -------
    dict
        The exit payload ansible-core emitted, with redaction applied.
    """
    set_module_args(args)
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured), pytest.raises(SystemExit):
        module.main()
    return typ.cast("dict[str, object]", json.loads(captured.getvalue()))
