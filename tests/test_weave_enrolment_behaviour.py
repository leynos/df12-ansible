"""Behaviour tests for user-wide Weave enrolment through global attributes.

These scenarios converge the weave role's ``tasks/legacy.yml`` and
``tasks/attributes.yml`` on localhost against a scratch owner home, then ask
real Git what ordinary and bypassing repositories resolve. They prove the
operator-visible contract of issue 227: enrolment is written, repaired,
enforced against later overrides, confined to reviewed source types, and still
bypassable per repository. Driver registration uses ``community.general`` and
is covered statically by ``test_weave_driver_registration`` and end to end by
the ``mcp_cli`` Molecule scenario.
"""

from __future__ import annotations

import stat
import sys
import typing as typ
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when
from test_weave_enrolment_utils import (
    DEFAULT_EXTENSIONS,
    OPERATOR_BEFORE,
    ConvergeResult,
    OwnerHome,
    checkout,
    commit,
    legacy_attributes,
    link_target,
    managed_block,
    migrated_attributes,
    read_text,
    remove_managed_block,
    seed_owner,
)

scenarios("features/weave_user_wide_enrolment.feature")


class Run(typ.TypedDict):
    """Converge results recorded by the scenario, in order."""

    results: list[ConvergeResult]
    first_attributes: str


@given("an owner home without global Git attributes", target_fixture="owner")
def owner_without_attributes(tmp_path: Path) -> OwnerHome:
    """Return a scratch owner whose Git configuration is empty."""
    return seed_owner(tmp_path)


@given("an owner home whose enrolment has converged", target_fixture="owner")
def owner_enrolled(tmp_path: Path, run: Run) -> OwnerHome:
    """Return a scratch owner after one successful enrolment converge."""
    owner = owner_without_attributes(tmp_path)
    converge(owner, run)
    assert run["results"][-1].returncode == 0, run["results"][-1].output
    return owner


@given(
    "an owner home with legacy Weave activation and operator lines",
    target_fixture="owner",
)
def owner_with_legacy(tmp_path: Path) -> OwnerHome:
    """Seed the legacy block, a markerless copy and operator-owned lines."""
    owner = owner_without_attributes(tmp_path)
    owner.default_attributes.parent.mkdir(parents=True)
    owner.default_attributes.write_text(legacy_attributes(), encoding="utf-8")
    return owner


@given(
    parsers.parse(
        'an owner home whose core.attributesFile is "{configured}" '
        "and holds legacy Weave activation"
    ),
    target_fixture="owner",
)
def owner_with_legacy_in_configured_file(tmp_path: Path, configured: str) -> OwnerHome:
    """Seed legacy activation in the file ``core.attributesFile`` selects."""
    owner = owner_with_attributes_file(tmp_path, configured)
    selected = owner.home / configured.removeprefix("~/")
    selected.parent.mkdir(parents=True)
    selected.write_text(legacy_attributes(), encoding="utf-8")
    return owner


@given(
    parsers.parse('an owner home whose global attributes file has mode "{mode}"'),
    target_fixture="owner",
)
def owner_with_attributes_mode(tmp_path: Path, mode: str) -> OwnerHome:
    """Seed an operator-owned attributes file with a restrictive mode."""
    owner = owner_without_attributes(tmp_path)
    owner.default_attributes.parent.mkdir(parents=True)
    owner.default_attributes.write_text(OPERATOR_BEFORE, encoding="utf-8")
    owner.default_attributes.chmod(int(mode, 8))
    return owner


@given(
    parsers.parse(
        'an owner home whose global attributes file links to a "{mode}" file'
    ),
    target_fixture="owner",
)
def owner_with_linked_attributes(tmp_path: Path, mode: str) -> OwnerHome:
    """Replace the attributes file with a symlink, as dotfile managers do."""
    owner = owner_without_attributes(tmp_path)
    target = link_target(owner)
    target.parent.mkdir(parents=True)
    target.write_text(OPERATOR_BEFORE, encoding="utf-8")
    target.chmod(int(mode, 8))
    owner.default_attributes.parent.mkdir(parents=True)
    owner.default_attributes.symlink_to(target)
    return owner


@given(
    parsers.parse('an owner home whose core.attributesFile is "{configured}"'),
    target_fixture="owner",
)
def owner_with_attributes_file(tmp_path: Path, configured: str) -> OwnerHome:
    """Point the owner's global ``core.attributesFile`` at *configured*."""
    owner = owner_without_attributes(tmp_path)
    result = owner.git("config", "--global", "core.attributesFile", configured)
    assert result.returncode == 0, result.stderr
    return owner


@given(
    parsers.parse('an owner home with XDG_CONFIG_HOME set to "{relative}"'),
    target_fixture="owner",
)
def owner_with_xdg(tmp_path: Path, relative: str) -> OwnerHome:
    """Export ``XDG_CONFIG_HOME`` beneath the owner's home."""
    owner = owner_without_attributes(tmp_path)
    owner.xdg_config_home = owner.home / relative
    return owner


@given(
    parsers.parse(
        'an owner home with XDG_CONFIG_HOME set to the relative path "{relative}"'
    ),
    target_fixture="owner",
)
def owner_with_relative_xdg(tmp_path: Path, relative: str) -> OwnerHome:
    """Export a relative ``XDG_CONFIG_HOME``, which no single file can serve."""
    owner = owner_without_attributes(tmp_path)
    owner.xdg_config_home = Path(relative)
    return owner


@given("a recording Weave driver is registered")
def recording_driver(owner: OwnerHome) -> None:
    """Register a driver that records each invocation and keeps our side."""
    driver = owner.root / "weave-driver"
    driver.write_text(
        f"#!{sys.executable}\n"
        "import pathlib, sys\n"
        f"pathlib.Path({str(owner.root / 'receipt')!r}).write_text(sys.argv[-1])\n",
        encoding="utf-8",
    )
    driver.chmod(0o755)
    command = f"{driver} %O %A %B %L %P"
    result = owner.git("config", "--global", "merge.weave.driver", command)
    assert result.returncode == 0, result.stderr


@pytest.fixture
def run() -> Run:
    """Return an empty converge record."""
    return {"results": [], "first_attributes": ""}


@when("the Weave enrolment converges")
@when("the Weave enrolment converges again")
def converge(owner: OwnerHome, run: Run) -> None:
    """Converge the enrolment tasks with the role defaults."""
    run["results"].append(owner.converge())
    if len(run["results"]) == 1 and owner.default_attributes.exists():
        run["first_attributes"] = read_text(owner.default_attributes)


@when(parsers.parse('the Weave enrolment converges with extensions "{extensions}"'))
def converge_with(owner: OwnerHome, run: Run, extensions: str) -> None:
    """Converge the enrolment tasks with an operator extension list."""
    run["results"].append(owner.converge(extensions=extensions.split(",")))


@when("the Weave enrolment converges in check mode")
def converge_check(owner: OwnerHome, run: Run) -> None:
    """Converge the enrolment tasks in check mode."""
    run["results"].append(owner.converge(check_mode=True))


@when("the managed enrolment block is removed by hand")
def remove_block(owner: OwnerHome) -> None:
    """Delete the managed block, leaving the rest of the file intact."""
    content = read_text(owner.default_attributes)
    owner.default_attributes.write_text(remove_managed_block(content), encoding="utf-8")


@when(parsers.parse('the operator appends "{line}" to the global attributes'))
def append_line(owner: OwnerHome, line: str) -> None:
    """Append an operator line after the managed block."""
    with owner.default_attributes.open("a", encoding="utf-8") as stream:
        stream.write(f"{line}\n")


@when(
    parsers.parse(
        'a Rust conflict is merged in a repository with "{attributes}" in "{source}"'
    )
)
def merge_rust_conflict(owner: OwnerHome, attributes: str, source: str) -> None:
    """Merge divergent edits to one Rust file under the given attributes."""
    repository = owner.repository("merge")
    if source != "none":
        prefix = ".git/" if source.startswith("info/") else ""
        target = repository / f"{prefix}{source}"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"{attributes}\n", encoding="utf-8")
    commit(owner, repository, "base")
    checkout(owner, repository, "-b", "other")
    commit(owner, repository, "theirs")
    checkout(owner, repository, "main")
    commit(owner, repository, "ours")
    merged = owner.git("merge", "--no-edit", "other", cwd=repository)
    # The recording driver keeps our side and succeeds; Git's text merge,
    # which every bypass selects, reports the divergent edit as a conflict.
    is_bypassed = source != "none"
    assert (merged.returncode != 0) is is_bypassed, (
        f"the merge must {'conflict' if is_bypassed else 'succeed'}: "
        f"{merged.stdout.strip()} {merged.stderr.strip()}"
    )


@then("the converge succeeds")
def converge_succeeds(run: Run) -> None:
    """Assert the last converge succeeded."""
    result = run["results"][-1]
    assert result.returncode == 0, result.output


@then("the converge succeeds without changes")
def converge_unchanged(run: Run) -> None:
    """Assert the last converge succeeded and reported no changes."""
    converge_succeeds(run)
    assert run["results"][-1].changed_count == 0, run["results"][-1].output


@then("the converge succeeds with changes")
def converge_changed(run: Run) -> None:
    """Assert the last converge succeeded and repaired something."""
    converge_succeeds(run)
    assert run["results"][-1].changed_count > 0, run["results"][-1].output


@then(parsers.parse('the converge fails reporting "{message}"'))
def converge_fails(run: Run, message: str) -> None:
    """Assert the last converge failed with *message* in its output."""
    result = run["results"][-1]
    assert result.returncode != 0, result.output
    assert message in " ".join(result.output.split()), result.output


@pytest.fixture
def probe_repository(owner: OwnerHome) -> Path:
    """Create the attribute-free repository that the resolution steps query.

    Setup lives here so the query step stays read-only. Pytest's ``tmp_path``
    owns the repository's cleanup.
    """
    return owner.repository("probe")


@then(parsers.parse('an attribute-free repository resolves "{path}" to "{expected}"'))
def resolves(
    owner: OwnerHome, probe_repository: Path, path: str, expected: str
) -> None:
    """Assert Git's effective merge attribute for *path*."""
    assert owner.merge_attribute(probe_repository, path) == expected, (
        f"{path} must resolve to merge={expected} in an attribute-free repository"
    )


@then("the global attributes match the first converge")
def matches_first(owner: OwnerHome, run: Run) -> None:
    """Assert the repair restored the file byte-for-byte."""
    assert run["first_attributes"], "the first converge must have written the file"
    assert read_text(owner.default_attributes) == run["first_attributes"], (
        "the repair must restore the first converge byte-for-byte"
    )


@then("the global attributes hold the operator lines and the managed block")
def migrated(owner: OwnerHome) -> None:
    """Assert legacy removal kept operator lines and only enrolled duplicates."""
    assert read_text(owner.default_attributes) == migrated_attributes(), (
        "migration must keep operator lines and append the managed block"
    )


@then(
    parsers.parse(
        'the file "{relative}" holds the operator lines and the managed block'
    )
)
def migrated_in(owner: OwnerHome, relative: str) -> None:
    """Assert the configured file was migrated exactly as the default would be."""
    assert read_text(owner.home / relative) == migrated_attributes(), (
        f"{relative} must keep operator lines and gain the managed block"
    )


@then(parsers.parse('the file "{relative}" holds the managed block'))
def holds_block(owner: OwnerHome, relative: str) -> None:
    """Assert the resolved attributes file holds exactly the managed block."""
    assert read_text(owner.home / relative) == managed_block(DEFAULT_EXTENSIONS), (
        f"{relative} must hold exactly the managed enrolment block"
    )


@then(parsers.parse('the default global attributes file has mode "{mode}"'))
def attributes_mode(owner: OwnerHome, mode: str) -> None:
    """Assert the attributes file's permission bits."""
    actual = stat.S_IMODE(owner.default_attributes.stat().st_mode)
    assert actual == int(mode, 8), f"expected mode {mode}, found {actual:04o}"


@then(
    parsers.parse(
        'the linked attributes target has mode "{mode}" and holds the managed block'
    )
)
def linked_target(owner: OwnerHome, mode: str) -> None:
    """Assert the link survives and its target keeps its mode and gains the block."""
    target = link_target(owner)
    assert owner.default_attributes.is_symlink(), "the symlink must be preserved"
    actual = stat.S_IMODE(target.stat().st_mode)
    assert actual == int(mode, 8), f"expected target mode {mode}, found {actual:04o}"
    assert read_text(target) == OPERATOR_BEFORE + managed_block(DEFAULT_EXTENSIONS), (
        "the managed block must be written through the link to its target"
    )


@then(
    parsers.parse(
        'the default global attributes file holds the managed block for "{extensions}"'
    )
)
def holds_block_for(owner: OwnerHome, extensions: str) -> None:
    """Assert the default attributes file holds exactly the block for *extensions*."""
    assert read_text(owner.default_attributes) == managed_block(
        tuple(extensions.split(","))
    ), f"the file must hold exactly the managed block for {extensions}"


@then(parsers.parse('nothing is created at the relative path "{relative}"'))
def nothing_at_relative_path(owner: OwnerHome, relative: str) -> None:
    """Assert a rejected relative target was not written under the converge cwd."""
    assert not (owner.root / relative).exists(), f"{relative} must not be created"


@then("the default global attributes file is absent")
def default_absent(owner: OwnerHome) -> None:
    """Assert nothing was written to Git's default attributes path."""
    assert not owner.default_attributes.exists(), (
        f"{owner.default_attributes} must not be written"
    )


@then(parsers.parse("the Weave driver {invocation}"))
def driver_invocation(owner: OwnerHome, invocation: str) -> None:
    """Assert whether the recording driver handled ``lib.rs``."""
    receipt = owner.root / "receipt"
    if invocation == "was invoked":
        assert receipt.is_file(), "an ordinary repository must merge through Weave"
        assert read_text(receipt) == "lib.rs", "the driver must receive the merged path"
    else:
        assert not receipt.exists(), "a bypassed repository must not invoke Weave"
