"""Edges of the release layout: links followed, names trusted, order of moves."""

from __future__ import annotations

import contextlib
import os
import typing as typ

import jinja2
import pytest
from admission_package_install import role_defaults
from admission_release_support import (
    REVS,
    SCRIPTS,
    deploy,
    idle,
    install_legacy,
    make_layout,
    runs,
    wanted,
    write_environment,
)
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    release_layout as layouts,
)
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    release_legacy as legacies,
)
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    release_processes as processes,
)
from test_admission_release_interruptions import InterruptedRunError, stopping_after

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("linked", ["tools", "tools/buildlimits", "."])
def test_a_removal_never_deletes_a_receipt_through_a_link(
    linked: str, tmp_path: Path
) -> None:
    """A linked part of a damaged install leads outside what may be removed."""
    outside = tmp_path / "outside"
    install = tmp_path / "install"
    environment = outside / "buildlimits" if linked == "tools" else outside
    write_environment(environment, wanted("old"))
    link = install if linked == "." else install / linked
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside)

    layouts.remove(install)

    assert list(outside.rglob("uv-receipt.toml")), "nothing outside was deleted"
    assert not os.path.lexists(install), "the install itself is gone"


@pytest.mark.parametrize("steps", range(10))
def test_a_stopped_first_upgrade_never_mixes_builds(steps: int, tmp_path: Path) -> None:
    """With the old commit kept, every command moves to the new one at once."""
    layout = make_layout(tmp_path)
    install_legacy(layout, wanted("old"))
    write_environment(layout.tool_dir(wanted("old").key) / "buildlimits", wanted("old"))
    assert legacies.record(layout, wanted("new"), "") is None, "the old is kept"

    with stopping_after(steps), contextlib.suppress(InterruptedRunError):
        deploy(layout, wanted("new"))

    assert len({runs(layout, script) for script in SCRIPTS}) == 1, "one build"


def test_a_build_failure_is_reported_without_its_credentials(tmp_path: Path) -> None:
    """A repository URL echoed by uv may carry a token."""
    layout = make_layout(tmp_path)
    install_legacy(layout, wanted("old"))
    failure = "fatal: https://user:s3cret@example.invalid/repo: not found"

    warning = legacies.record(layout, wanted("new"), failure)

    assert warning is not None, "the old commit was not kept"
    assert "s3cret" not in warning, warning
    assert "example.invalid/repo" in warning, "the rest of the reason stays"


def test_the_previous_release_is_never_rebuilt_over(tmp_path: Path) -> None:
    """A commit sharing its prefix takes another directory."""
    layout = make_layout(tmp_path)
    first = wanted("old")
    twin = layouts.Wanted(first.repository, first.rev[:12] + "f" * 28, "3.14", SCRIPTS)
    kept = deploy(layout, first)
    deploy(layout, wanted("new"))

    name, build = layouts.choose(layout, twin, idle)

    assert build, "the twin is not installed"
    assert name != kept, "the rollback release stays"


@pytest.mark.parametrize("script", ["/bin/sh", "../escape", "..", "a/b"])
def test_a_script_name_that_is_a_path_is_refused(script: str, tmp_path: Path) -> None:
    """A link is only ever made inside the bin directory."""
    layout = make_layout(tmp_path)
    deploy(layout, wanted("old"))
    build = layouts.Wanted(
        wanted("new").repository, REVS["new"], "3.14", (*SCRIPTS, script)
    )
    write_environment(layout.tool_dir(build.key) / "buildlimits", build)

    with pytest.raises(layouts.ReleaseError):
        layouts.switch(layout, build, build.key)


def test_a_mapped_file_alone_keeps_a_release_in_use(tmp_path: Path) -> None:
    """A loaded extension names its release when the command line does not."""
    proc = tmp_path / "proc"
    (proc / "7").mkdir(parents=True)
    (proc / "7/cmdline").write_bytes(b"python\0")
    (proc / "7/maps").write_bytes(os.fsencode(f"7f00 r-xp {tmp_path}/one/lib/x.so\n"))

    assert processes.scanner(proc=proc)(tmp_path / "one"), "the map names it"


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ({"XDG_DATA_HOME": "/srv/data"}, "/srv/data/buildlimits-releases"),
        ({"XDG_DATA_HOME": "data"}, "/home/o/.local/share/buildlimits-releases"),
        ({}, "/home/o/.local/share/buildlimits-releases"),
    ],
    ids=["absolute", "relative", "unset"],
)
def test_the_default_releases_directory_follows_xdg(
    environment: dict[str, str], expected: str
) -> None:
    """Only an absolute XDG_DATA_HOME counts."""
    template = typ.cast("str", role_defaults()["admission_releases_dir"])

    rendered = (
        jinja2
        .Environment(autoescape=False)
        .from_string(template)
        .render(ansible_env=environment, admission_home="/home/o")
    )

    assert rendered == expected, rendered
