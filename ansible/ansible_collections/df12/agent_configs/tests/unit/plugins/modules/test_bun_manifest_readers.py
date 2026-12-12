"""Exercise operator-edited Bun manifest shapes."""

import dataclasses
import json
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import bun_common
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_is,
)


@dataclasses.dataclass(frozen=True, slots=True)
class BunManifestShapeCase:
    """One manifest shape a reader must tolerate without raising."""

    document: object
    expected: object
    description: str


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            BunManifestShapeCase(
                document=[1, 2, 3],
                expected=None,
                description="a JSON array root",
            ),
            id="array-root",
        ),
        pytest.param(
            BunManifestShapeCase(
                document="not-an-object",
                expected=None,
                description="a JSON string root",
            ),
            id="string-root",
        ),
        pytest.param(
            BunManifestShapeCase(
                document=42,
                expected=None,
                description="a JSON number root",
            ),
            id="number-root",
        ),
        pytest.param(
            BunManifestShapeCase(
                document=None,
                expected=None,
                description="a JSON null root",
            ),
            id="null-root",
        ),
        pytest.param(
            BunManifestShapeCase(
                document={"version": 123},
                expected=None,
                description="a non-string version",
            ),
            id="non-string-version",
        ),
        pytest.param(
            BunManifestShapeCase(
                document={"version": ["1.2.3"]},
                expected=None,
                description="a list where a version is expected",
            ),
            id="list-version",
        ),
    ],
)
def test_bun_read_installed_version_tolerates_manifest_shapes(
    tmp_path: Path,
    case: BunManifestShapeCase,
) -> None:
    """Return ``None`` rather than raising for a manifest of the wrong shape.

    Parameters
    ----------
    tmp_path : Path
        Directory holding the manifest under test.
    case : BunManifestShapeCase
        Manifest document to write and the value the reader should report.

    Asserted behaviour
    ------------------
    A manifest is operator-editable and may hold any JSON value. A file whose
    root is not an object, or whose ``version`` is not a string, records no
    usable version, so the reader reports ``None`` instead of raising
    ``AttributeError`` or reporting a non-string as an installed version.
    """
    package_json = tmp_path / "package.json"
    package_json.write_text(json.dumps(case.document))

    assert_is(
        bun_common.read_installed_version(package_json),
        case.expected,
        f"a manifest holding {case.description} records no installed version",
    )


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            BunManifestShapeCase(
                document=[1, 2, 3],
                expected=None,
                description="a JSON array root",
            ),
            id="array-root",
        ),
        pytest.param(
            BunManifestShapeCase(
                document={"dependencies": ["css-view"]},
                expected=None,
                description="a list where dependencies are expected",
            ),
            id="list-dependencies",
        ),
        pytest.param(
            BunManifestShapeCase(
                document={"dependencies": "css-view"},
                expected=None,
                description="a string where dependencies are expected",
            ),
            id="string-dependencies",
        ),
        pytest.param(
            BunManifestShapeCase(
                document={"dependencies": {}},
                expected=None,
                description="no entry for the package",
            ),
            id="absent-entry",
        ),
        pytest.param(
            BunManifestShapeCase(
                document={"dependencies": {"css-view": {"git": "https://x"}}},
                expected=None,
                description="an object where a target is expected",
            ),
            id="non-string-target",
        ),
    ],
)
def test_bun_read_installed_target_tolerates_manifest_shapes(
    tmp_path: Path,
    case: BunManifestShapeCase,
) -> None:
    """Return ``None`` rather than raising for a manifest of the wrong shape.

    Parameters
    ----------
    tmp_path : Path
        Directory holding the manifest under test.
    case : BunManifestShapeCase
        Manifest document to write and the value the reader should report.

    Asserted behaviour
    ------------------
    Only an object under ``dependencies`` holding a string for the named
    package is a recorded target. Every other shape, including an entry that is
    an object, records nothing, so the reader reports ``None`` and the caller
    installs from the requested spec instead of comparing against a value it
    cannot use.
    """
    global_dir = tmp_path / "global"
    global_dir.mkdir()
    (global_dir / "package.json").write_text(json.dumps(case.document))

    assert_is(
        bun_common.read_installed_target(global_dir, "css-view"),
        case.expected,
        f"a manifest holding {case.description} records no install target",
    )


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            BunManifestShapeCase(
                document=[1, 2, 3],
                expected=False,
                description="a JSON array root",
            ),
            id="array-root",
        ),
        pytest.param(
            BunManifestShapeCase(
                document={"trustedDependencies": {"css-view": True}},
                expected=False,
                description="an object where a trust list is expected",
            ),
            id="object-trust-list",
        ),
        pytest.param(
            BunManifestShapeCase(
                document={"trustedDependencies": {"@scope/tool": True}},
                expected=False,
                description="an object naming the package as a key",
            ),
            id="object-trust-list-naming-package",
        ),
        pytest.param(
            BunManifestShapeCase(
                document={"trustedDependencies": "css-view"},
                expected=False,
                description="a string where a trust list is expected",
            ),
            id="string-trust-list",
        ),
        pytest.param(
            BunManifestShapeCase(
                document={"trustedDependencies": "@scope/tool"},
                expected=False,
                description="a string containing the package name",
            ),
            id="string-trust-list-containing-package",
        ),
        pytest.param(
            BunManifestShapeCase(
                document={"trustedDependencies": []},
                expected=False,
                description="an empty trust list",
            ),
            id="empty-trust-list",
        ),
        pytest.param(
            BunManifestShapeCase(
                document={"trustedDependencies": ["@scope/tool"]},
                expected=True,
                description="the package listed as trusted",
            ),
            id="trusted",
        ),
    ],
)
def test_bun_is_trusted_dependency_tolerates_manifest_shapes(
    tmp_path: Path,
    case: BunManifestShapeCase,
) -> None:
    """Report trust only for a list that actually names the package.

    Parameters
    ----------
    tmp_path : Path
        Directory holding the manifest under test.
    case : BunManifestShapeCase
        Manifest document to write and the trust the reader should report.

    Asserted behaviour
    ------------------
    ``trustedDependencies`` is operator-editable, so it may hold a non-list in
    which ``in`` would test keys or substrings rather than entries. The object
    and string cases name the package in a way ``in`` alone would accept, so a
    reader that dropped the ``isinstance`` guard would report trust the manifest
    does not express. Only a list containing the package name reports trust;
    every other shape reports ``False`` and the run trusts the package
    explicitly.
    """
    global_dir = tmp_path / "global"
    global_dir.mkdir()
    (global_dir / "package.json").write_text(json.dumps(case.document))

    assert_is(
        bun_common.is_trusted_dependency(global_dir, "@scope/tool"),
        case.expected,
        f"a manifest holding {case.description} should report {case.expected}",
    )
