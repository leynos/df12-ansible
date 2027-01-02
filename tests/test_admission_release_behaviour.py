"""Behaviour tests for switching between releases of the admission package."""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from admission_release_support import (
    SCRIPTS,
    deploy,
    idle,
    make_layout,
    runs,
    wanted,
    write_environment,
)
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    release_layout as layouts,
)
from pytest_bdd import given, parsers, scenarios, then, when

if typ.TYPE_CHECKING:
    from pathlib import Path

scenarios("features/admission_releases.feature")


@dc.dataclass(slots=True)
class Host:
    """A disposable host: its layout and the releases deployed to it."""

    layout: layouts.Layout
    releases: dict[str, str] = dc.field(default_factory=dict)

    def path(self, version: str) -> Path:
        """Return the directory of the release built for *version*."""
        return self.layout.releases / wanted(version).key


@given("the old build is active", target_fixture="host")
def old_build_is_active(tmp_path: Path) -> Host:
    """Deploy the old build to an empty host."""
    host = Host(make_layout(tmp_path))
    host.releases["old"] = deploy(host.layout, wanted("old"))
    return host


@given("an interrupted build of the new release")
def interrupted_build(host: Host) -> None:
    """Leave the scripts of a build that never wrote its receipt."""
    environment = host.layout.tool_dir(wanted("new").key) / "buildlimits"
    write_environment(environment, wanted("new"), SCRIPTS[:1])
    (environment / "uv-receipt.toml").unlink()


@given("the active release has lost a command")
def lost_command(host: Host) -> None:
    """Delete one script from the release in use."""
    (host.layout.scripts_dir(host.releases["old"]) / SCRIPTS[0]).unlink()


@when(parsers.parse("the host moves to the {version} build"))
def move(host: Host, version: str) -> None:
    """Deploy another build."""
    host.releases[version] = deploy(host.layout, wanted(version))


@when("the host moves to the old build from another repository")
def move_repository(host: Host) -> None:
    """Deploy the same commit from somewhere else."""
    build = wanted("old", "https://example.invalid/fork")
    host.releases["fork"] = deploy(host.layout, build)


@when("unused releases are retired")
def retire(host: Host) -> None:
    """Remove what nothing uses."""
    for path in layouts.retirable(host.layout, idle):
        layouts.remove(path)


@when("unused releases are retired while the old release is in use")
def retire_in_use(host: Host) -> None:
    """Remove what nothing uses, with a process in the old release."""
    busy = host.path("old")
    for path in layouts.retirable(host.layout, lambda found: found == busy):
        layouts.remove(path)


@then(parsers.parse("every command runs the {version} build"))
def every_command_runs(host: Host, version: str) -> None:
    """Each public link runs the named build."""
    for script in SCRIPTS:
        assert runs(host.layout, script) == wanted(version).rev, script


@then(parsers.parse("the {version} release is still installed"))
def still_installed(host: Host, version: str) -> None:
    """Require the release directory to remain."""
    assert host.path(version).is_dir(), f"{version} must be kept"


@then(parsers.parse("the {version} release is removed"))
def removed(host: Host, version: str) -> None:
    """Require the release directory to be gone."""
    assert not host.path(version).exists(), f"{version} must be retired"


@then("the directory that was damaged is kept")
def damaged_kept(host: Host) -> None:
    """Require the release that was active to be left as it was."""
    assert host.path("old").is_dir(), "an active release is never rebuilt in place"
    assert layouts.active_release(host.layout) != wanted("old").key, "moved aside"


@then("the new release does not count as active")
def new_not_active(host: Host) -> None:
    """Require that a release merely present does not count as active."""
    assert host.path("new").is_dir(), "the rollback leaves it installed"
    assert not layouts.active_matches(host.layout, wanted("new")), "only present"
    assert layouts.active_matches(host.layout, wanted("old")), "the links decide"


@then("the active release is a second one for the old commit")
def second_release(host: Host) -> None:
    """Require the first release of the commit to be left alone."""
    assert host.releases["fork"] == f"{wanted('old').key}+1", "built beside"
    assert layouts.active_release(host.layout) == host.releases["fork"], "switched"
