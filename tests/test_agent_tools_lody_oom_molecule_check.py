"""The Molecule scenario's settings check reads a running helper's arguments.

Its expressions are evaluated here with Ansible's templating over the files a
converged host would hold, since a fault in them otherwise shows only in CI.
"""

from __future__ import annotations

import base64
import typing as typ

import pytest
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar
from test_agent_tools_lody_oom_tiers import ROLE
from test_yaml_task_utils import load_yaml_tasks

SCENARIO = ROLE / "molecule/rocky10-codegraph-daemon/lody_oom_tiers.yml"
_CHECK = "Require the settings in the drop-in, the unit and the running helper"
_SETTINGS = {
    "--lody-score": "150",
    "--agent-score": "300",
    "--work-score": "800",
    "--agent-binaries": "~/.lody/agent-binaries",
    "--interval": "3",
}


def _slurped(text: str) -> dict[str, str]:
    """Return what `slurp` registers for a file holding `text`."""
    return {"content": base64.b64encode(text.encode()).decode()}


def _passes(running: dict[str, str]) -> bool:
    """Evaluate the check against a helper running with these settings."""
    task = next(
        task for task in load_yaml_tasks(SCENARIO) if task.get("name") == _CHECK
    )
    unit = " ".join(f"{name} {value}" for name, value in _SETTINGS.items())
    words = ["python3", "helper", *(w for item in running.items() for w in item)]
    variables: dict[str, object] = {
        "agent_tools_fixture_tier_files": {
            "results": [_slurped("OOMScoreAdjust=150\n"), _slurped(unit)]
        },
        "agent_tools_fixture_tier_cmdline": _slurped("\0".join(words) + "\0"),
    }
    for name, expression in typ.cast("dict[str, str]", task["vars"]).items():
        variables[name] = Templar(loader=DataLoader(), variables=variables).template(
            expression
        )
    templar = Templar(loader=DataLoader(), variables=variables)
    assertion = typ.cast("dict[str, list[str]]", task["ansible.builtin.assert"])
    return all(
        str(
            templar.template("{% if " + condition + " %}True{% else %}False{% endif %}")
        )
        == "True"
        for condition in assertion["that"]
    )


def test_the_configured_settings_pass() -> None:
    """The NUL-separated arguments are split into words."""
    assert _passes(_SETTINGS), "the converged settings must be accepted"


@pytest.mark.parametrize("name", sorted(_SETTINGS))
def test_each_setting_of_the_running_helper_is_checked(name: str) -> None:
    """A helper running with another value is caught."""
    assert not _passes(_SETTINGS | {name: "9"}), f"{name} went unchecked"
