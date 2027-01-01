"""Keep the agent configuration collection's module table complete."""

from __future__ import annotations

import re

from conftest import REPO_ROOT

COLLECTION = REPO_ROOT / "ansible/ansible_collections/df12/agent_configs"


def test_the_readme_lists_every_module_once_in_order() -> None:
    """A module missing from the table is one nobody finds."""
    readme = (COLLECTION / "README.md").read_text(encoding="utf-8")
    listed = re.findall(r"^\| `(\w+)`", readme, re.MULTILINE)
    modules = sorted(
        path.stem
        for path in (COLLECTION / "plugins/modules").glob("*.py")
        if path.stem != "__init__"
    )

    assert listed == modules, "the README table and plugins/modules differ"
