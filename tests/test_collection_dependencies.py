"""Protect the package-manager ownership boundary between the collections."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1] / "ansible" / "ansible_collections"


@pytest.mark.parametrize(
    ("collection", "dependencies"),
    [
        ("df12/agent_configs", {"df12.packaging": ">=0.1.0"}),
        ("df12/packaging", {}),
    ],
)
def test_collection_dependencies_follow_package_ownership(
    collection: str, dependencies: dict[str, str]
) -> None:
    """Installation metadata must follow implementation ownership without a cycle."""
    metadata = yaml.safe_load(
        (ROOT / collection / "galaxy.yml").read_text(encoding="utf-8")
    )
    assert metadata["dependencies"] == dependencies, (
        "Collection dependencies must follow package-manager ownership"
    )


def test_packaging_utilities_do_not_require_agent_configuration() -> None:
    """Package primitives must be deployable independently of the agent collection."""
    imports = []
    for path in (ROOT / "df12" / "packaging" / "plugins").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            match node:
                case ast.ImportFrom(module=module) if module:
                    imports.append((path, module))
                case ast.Import(names=names):
                    imports.extend((path, alias.name) for alias in names)
    assert not [
        (path, module)
        for path, module in imports
        if module.startswith("ansible_collections.df12.agent_configs.")
    ], "Packaging primitives must not import the agent configuration collection"
