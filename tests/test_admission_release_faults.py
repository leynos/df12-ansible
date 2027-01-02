"""Faults a release layout has to survive, beyond an interrupted switch.

A removal stopped part way through a tree, a path too long for a direct
interpreter line, a release whose commands do not start, a moved releases
directory, and links that somebody else made.
"""

from __future__ import annotations

import importlib.util
import itertools
import shutil
import subprocess
import sys
import typing as typ
from pathlib import Path
from unittest import mock

import pytest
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
    release_processes as processes,
)
from ansible_collections.df12.buildlimits.plugins.modules import admission_release

if typ.TYPE_CHECKING:
    import collections.abc as cabc

LOOP = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/buildlimits/roles/admission/molecule"
    / "rocky10/files/compile_loop.py"
)
# The order in which a stopped removal may have taken the parts of a release.
PARTS = ("tools/buildlimits/lib", "tools/buildlimits/bin", "bin")


class StoppedError(Exception):
    """Stands in for the run being killed."""


def stopping_rmtree(order: tuple[str, ...], count: int) -> cabc.Callable[[Path], None]:
    """Return an `rmtree` that removes *count* of *order*'s parts, then dies.

    Returns
    -------
    Callable[[Path], None]
        The replacement.
    """
    whole = shutil.rmtree

    def rmtree(path: Path) -> None:
        """Remove some of the tree and stop.

        Raises
        ------
        StoppedError
            Always.
        """
        for part in order[:count]:
            if (path / part).is_dir():
                whole(path / part)
        raise StoppedError

    return rmtree


@pytest.mark.parametrize("order", list(itertools.permutations(PARTS)))
@pytest.mark.parametrize("count", [1, 2])
def test_a_removal_stopped_inside_the_tree_leaves_no_usable_release(
    order: tuple[str, ...], count: int, tmp_path: Path
) -> None:
    """A half-removed release is never switched to."""
    layout = make_layout(tmp_path)
    name = deploy(layout, wanted("old"))
    (layout.tool_dir(name) / "buildlimits/lib").mkdir()
    (layout.releases / name / "bin").mkdir()

    with (
        mock.patch.object(shutil, "rmtree", stopping_rmtree(order, count)),
        pytest.raises(StoppedError),
    ):
        layouts.remove(layout.releases / name)

    assert not layouts.usable(layout, name, wanted("old")), (
        "a half-removed release is not usable"
    )


def test_a_stopped_removal_of_the_legacy_environment_drops_its_receipt(
    tmp_path: Path,
) -> None:
    """The older environment loses its receipt before anything else."""
    legacy = tmp_path / "uv-tools/buildlimits"
    write_environment(legacy, wanted("old"))

    with (
        mock.patch.object(shutil, "rmtree", stopping_rmtree((), 0)),
        pytest.raises(StoppedError),
    ):
        layouts.remove(legacy)

    assert not (legacy / "uv-receipt.toml").exists(), "the receipt goes first"


def test_releases_are_named_by_a_short_commit(tmp_path: Path) -> None:
    """A twelve-digit prefix names the directory; the receipt proves the rest."""
    layout = make_layout(tmp_path)
    first = wanted("old")
    twin = layouts.Wanted(first.repository, first.rev[:12] + "f" * 28, "3.14", SCRIPTS)

    assert deploy(layout, first) == f"{first.rev[:12]}-py3.14", "the prefix names it"
    assert deploy(layout, twin) == f"{first.rev[:12]}-py3.14+1", "a shared prefix"
    assert runs(layout, SCRIPTS[0]) == twin.rev, "the newer build runs"


def test_a_long_home_still_gets_a_direct_interpreter_line() -> None:
    """The default layout of the longest user name stays within uv's limit."""
    home = Path("/home") / ("u" * 32)  # the longest name useradd takes
    layout = layouts.Layout(
        home / ".local/share/buildlimits-releases", home / ".local/bin"
    )
    name = f"{wanted('old').key}+1"

    line = f"#!{layout.scripts_dir(name)}/python\n"
    assert len(line) <= layouts.SHEBANG_LIMIT, "within uv's limit"


def write_wrapper(script: Path, interpreter: Path) -> None:
    """Write a script the way uv does when the interpreter line is too long."""
    script.write_text(
        f"#!/bin/sh\n'''exec' '{interpreter}' \"$0\" \"$@\"\n' '''\n"
        "print(flush=True)\ninput()\n",
        encoding="utf-8",
    )
    script.chmod(0o755)


def test_a_wrapper_script_is_warned_about_and_found_running(tmp_path: Path) -> None:
    """The `/bin/sh` form costs a shell per compile, and is still seen in use."""
    layout = make_layout(tmp_path / ("long " * 2))
    name = f"{wanted('old').key}"
    folder = layout.scripts_dir(name)
    folder.mkdir(parents=True)
    (folder / "python").symlink_to(sys.executable)
    write_wrapper(folder / "build-limits-rustc", folder / "python")

    warning = layouts.shebang_warning(layout, name)
    assert warning is not None, "the wrapper is reported"
    assert "/bin/sh" in warning, warning
    with subprocess.Popen(
        [folder / "build-limits-rustc"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as child:
        try:
            assert child.stdout is not None, "the child reports its start"
            child.stdout.readline()
            assert processes.scanner()(layout.releases / name), "found running"
        finally:
            child.communicate(b"\n")


def test_a_direct_interpreter_line_is_not_warned_about(tmp_path: Path) -> None:
    """The usual form passes silently."""
    layout = make_layout(tmp_path)
    folder = layout.scripts_dir("one")
    folder.mkdir(parents=True)
    (folder / "build-limits-rustc").write_text(f"#!{folder}/python\n", "utf-8")

    assert layouts.shebang_warning(layout, "one") is None, "nothing to report"


@pytest.mark.parametrize("reused", [False, True], ids=["new", "reused"])
def test_a_release_that_does_not_start_is_never_switched_to(
    reused: bool,
    tmp_path: Path,
) -> None:
    """Files alone prove nothing: the release has to answer `--help`."""
    layout = make_layout(tmp_path)
    deploy(layout, wanted("old"))
    if reused:
        name = deploy(layout, wanted("new"))
        deploy(layout, wanted("old"))
    else:
        name = wanted("new").key
        write_environment(layout.tool_dir(name) / "buildlimits", wanted("new"))
    status = layout.scripts_dir(name) / "build-limits-status"
    status.write_text("#!/nonexistent/python\n", encoding="utf-8")

    with pytest.raises(layouts.ReleaseError, match="--help"):
        layouts.switch(layout, wanted("new"), name)

    ran = {runs(layout, script) for script in SCRIPTS}
    assert ran == {REVS["old"]}, "the old release still runs"


def test_a_moved_releases_directory_counts_while_it_runs(tmp_path: Path) -> None:
    """The old directory is the active install until the new one replaces it."""
    before = make_layout(tmp_path / "before")
    deploy(before, wanted("old"))
    after = layouts.Layout(tmp_path / "after", before.bin_dir, before.legacy)
    after.releases.mkdir()

    assert layouts.active_matches(after, wanted("old")), "its receipt says so"
    assert not layouts.active_matches(after, wanted("new")), (
        "its receipt names the old build"
    )
    outside = layouts.outside(after, wanted("old"))
    assert len(outside) == 1, "the old environment is reported"

    deploy(after, wanted("old"))
    for path in layouts.retirable(after, idle):
        layouts.remove(path)

    assert outside[0].joinpath("uv-receipt.toml").is_file(), "left in place"
    assert layouts.outside(after, wanted("old")) == [], "nothing outside any more"


def test_a_move_takes_every_link_the_release_provides(tmp_path: Path) -> None:
    """A link the role does not require must not stay in the old directory."""
    extra = "build-limits-metrics"
    scripts = (*SCRIPTS, extra)
    before = make_layout(tmp_path / "before")
    deploy(before, wanted("old"), scripts)
    after = layouts.Layout(tmp_path / "after", before.bin_dir, before.legacy)
    after.releases.mkdir()

    deploy(after, wanted("old"), scripts)
    shutil.rmtree(before.releases)

    assert extra not in wanted("old").required, "the case under test"
    assert runs(after, extra) == REVS["old"], "not left dangling"


def test_the_legacy_environment_counts_as_active_for_recording(
    tmp_path: Path,
) -> None:
    """A recording host at the pin migrates in one run; a new pin is staged."""
    layout = make_layout(tmp_path)
    install_legacy(layout, wanted("old"))

    assert layouts.active_matches(layout, wanted("old")), "the legacy receipt names it"
    assert not layouts.active_matches(layout, wanted("new")), "a new pin is staged"


def test_somebody_elses_alias_is_kept(tmp_path: Path) -> None:
    """Only links named for their target are the role's to change."""
    layout = make_layout(tmp_path)
    deploy(layout, wanted("old"))
    alias = layout.bin_dir / "bls"
    alias.symlink_to("build-limits-status")
    pinned = layout.bin_dir / "old-status"
    pinned.symlink_to(layout.scripts_dir(wanted("old").key) / "build-limits-status")

    deploy(layout, wanted("new"))
    deploy(layout, wanted("newest"))

    assert layouts.is_current(layout, wanted("newest")), "the deployed build is current"
    assert alias.is_symlink(), "the alias is not ours to remove"
    removable = layouts.retirable(layout, idle)
    assert layout.releases / wanted("old").key not in removable, "a held release"
    assert runs(layout, "old-status") == REVS["old"], "the alias still runs it"


def test_a_link_to_the_releases_directory_names_no_release(tmp_path: Path) -> None:
    """A link to the directory itself leads into none of them."""
    layout = make_layout(tmp_path)
    link = tmp_path / "link"
    link.symlink_to(layout.releases)

    assert layout.release_of(link) is None, "no release is named"


class RefusedError(Exception):
    """What `fail_json` raises here."""


@pytest.mark.parametrize("state", ["prepared", "switched"])
@pytest.mark.parametrize("name", ["..", "../bin", "current", "", "/absent/elsewhere"])
def test_the_module_refuses_a_name_that_is_not_a_release(
    state: str, name: str, tmp_path: Path
) -> None:
    """A name from outside the plan never reaches a removal or a link."""
    layout = make_layout(tmp_path)
    module = mock.Mock(check_mode=False)
    module.params = {
        "state": state,
        "name": name,
        "releases_dir": str(layout.releases),
        "bin_dir": str(layout.bin_dir),
        "legacy_dir": None,
        "repository": wanted("old").repository,
        "rev": wanted("old").rev,
        "python": "3.14",
        "required": list(SCRIPTS),
    }
    module.fail_json.side_effect = RefusedError

    # Nothing may really be removed, whatever the module makes of the name.
    with mock.patch.object(shutil, "rmtree") as rmtree, pytest.raises(RefusedError):
        admission_release.run(module)

    rmtree.assert_not_called()


def test_a_compile_loop_that_runs_out_of_compiles_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A load that ended by itself would prove nothing about the move."""
    spec = importlib.util.spec_from_file_location("compile_loop", LOOP)
    assert spec is not None, "the fixture is importable"
    assert spec.loader is not None, "the fixture is importable"
    loop = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loop)

    with mock.patch.object(loop, "LIMIT", 2):
        status = loop.main(["/bin/true", str(tmp_path)])

    printed = capsys.readouterr().out
    assert status == 1, printed
    assert "limit of 2" in printed, printed


def test_a_compile_load_whose_first_compile_is_refused_never_reports_ready(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A load that cannot compile at all must stop before the move, with why."""
    adapter = tmp_path / "refused"
    adapter.write_text("#!/bin/sh\necho 'soft limit too high' >&2\nexit 1\n", "utf-8")
    adapter.chmod(0o755)
    spec = importlib.util.spec_from_file_location("compile_loop", LOOP)
    assert spec is not None, "the fixture is importable"
    assert spec.loader is not None, "the fixture is importable"
    loop = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loop)

    with mock.patch.object(loop, "LIMIT", 3):
        status = loop.main([str(adapter), str(tmp_path)])

    printed = capsys.readouterr().out
    assert status == 1, printed
    assert not (tmp_path / "ready.json").exists(), "never reported as running"
    assert '"compiles": 1' in printed, "it stops at the first compile"
    assert "soft limit too high" in printed, "with the adapter's reason"
