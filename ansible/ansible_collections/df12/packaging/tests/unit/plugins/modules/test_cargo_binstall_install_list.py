"""Test Cargo installed-package listing parsing and failures."""

from __future__ import annotations

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    cargo_package_metadata as cargo_metadata,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    assert_equal,
    assert_is,
)


def test_cargo_binstall_parses_installed_version() -> None:
    """Parse an installed registry package and ignore other package entries."""
    received: list[tuple[list[str], dict[str, str] | None]] = []

    def fake_run(
        module: object,
        cmd: list[str],
        env: dict[str, str] | None = None,
    ) -> tuple[int, str, str]:
        """Record the query and return a canned listing."""
        received.append((cmd, env))
        return 0, "cargo-nextest v0.9.100:\n    nextest\nother v1.0.0:\n", ""

    assert_equal(
        cargo_metadata.read_installed_package(
            cargo_metadata.InstalledPackageQuery(
                module=object(),
                cargo_bin="/usr/bin/cargo",
                crate_name="cargo-nextest",
                env={},
            ),
            command_runner=fake_run,
        ),
        cargo_metadata.InstalledPackage(version="0.9.100"),
        "cargo_binstall should parse installed package metadata",
    )
    assert_is(
        cargo_metadata.read_installed_package(
            cargo_metadata.InstalledPackageQuery(
                module=object(),
                cargo_bin="/usr/bin/cargo",
                crate_name="missing",
                env={},
            ),
            command_runner=fake_run,
        ),
        None,
        "cargo_binstall should return None for a missing package",
    )
    assert_equal(
        received,
        [
            (["/usr/bin/cargo", "install", "--list"], {}),
            (["/usr/bin/cargo", "install", "--list"], {}),
        ],
        "cargo_binstall must run the installed-list query through its injected runner",
    )


def test_cargo_binstall_parses_source_qualified_installed_version() -> None:
    """Parse a Cargo Git-install entry from the installed package listing."""

    def fake_run(
        module: object, cmd: list[str], env: dict[str, str] | None = None
    ) -> tuple[int, str, str]:
        """Return a listing with a tagged Git source."""
        return (
            0,
            "mcp v0.6.2 (https://github.com/avelino/mcp.git?tag=v0.6.2#abc1234):\n",
            "",
        )

    assert_equal(
        cargo_metadata.read_installed_package(
            cargo_metadata.InstalledPackageQuery(
                module=object(),
                cargo_bin="/usr/bin/cargo",
                crate_name="mcp",
                env={},
            ),
            command_runner=fake_run,
        ),
        cargo_metadata.InstalledPackage(
            version="0.6.2",
            git_url="https://github.com/avelino/mcp.git",
            git_tag="v0.6.2",
        ),
        "cargo_binstall should retain Git source identity",
    )


def test_cargo_binstall_parses_tagless_source_without_revision_fragment() -> None:
    """Parse a tagless Cargo Git source without retaining its revision fragment."""

    def fake_run(
        module: object, cmd: list[str], env: dict[str, str] | None = None
    ) -> tuple[int, str, str]:
        """Return a listing with a tagless Git source."""
        return 0, "mcp v0.6.2 (https://github.com/avelino/mcp.git#abc1234):\n", ""

    assert_equal(
        cargo_metadata.read_installed_package(
            cargo_metadata.InstalledPackageQuery(
                module=object(),
                cargo_bin="/usr/bin/cargo",
                crate_name="mcp",
                env={},
            ),
            command_runner=fake_run,
        ),
        cargo_metadata.InstalledPackage(
            version="0.6.2",
            git_url="https://github.com/avelino/mcp.git",
            git_tag=None,
        ),
        "cargo_binstall must omit an unrequested Git revision from source identity",
    )


def test_cargo_binstall_fails_when_install_list_fails() -> None:
    """Expose Cargo's installed-list command failure to the module boundary."""
    with pytest.raises(cargo_metadata.InstalledPackageQueryError) as exc:
        cargo_metadata.read_installed_package(
            cargo_metadata.InstalledPackageQuery(
                module=object(),
                cargo_bin="/usr/bin/cargo",
                crate_name="tool",
                env={},
            ),
            command_runner=lambda module, cmd, env: (1, "", "boom"),
        )
    assert_equal(
        exc.value.cmd,
        ["/usr/bin/cargo", "install", "--list"],
        "cargo_binstall should expose the failed install-list command",
    )
    assert_equal(
        exc.value.stderr, "boom", "cargo_binstall should preserve Cargo stderr"
    )
