"""Contract test for the admission scenario's transfer checks.

The Podman mount investigation (#288) reads what the connection plugin did for
a transfer. A count of operations means nothing without a transfer that would
fail if the path the plugin chose were wrong, so the scenario must exercise
both directions with content, ownership and modes that can disagree.

This test parses the verify playbook and requires each transfer case to be
present, because a deleted assertion leaves a scenario that still passes and
still reports transfers.
"""

from __future__ import annotations

import typing as typ

import pytest
import yaml
from coderabbit_cli_test_utils import REPO_ROOT

VERIFY_PLAYBOOK: typ.Final = (
    REPO_ROOT
    / "ansible"
    / "ansible_collections"
    / "df12"
    / "buildlimits"
    / "roles"
    / "admission"
    / "molecule"
    / "rocky10"
    / "verify.yml"
)
TRANSFER_BLOCK: typ.Final = "Exercise the connection's file transfers"


def _transfer_block() -> dict[str, object]:
    """Return the transfer block from the verify playbook.

    Returns
    -------
    dict[str, object]
        The block task, which carries the nested ``block`` and ``always``
        lists.
    """
    document = yaml.safe_load(VERIFY_PLAYBOOK.read_text(encoding="utf-8"))
    tasks = document[0]["tasks"]
    matches = [task for task in tasks if task.get("name") == TRANSFER_BLOCK]
    assert len(matches) == 1, (
        f"the verify playbook must declare exactly one {TRANSFER_BLOCK!r} block, "
        f"found {len(matches)}"
    )
    return matches[0]


def _step_names(block: dict[str, object]) -> list[str]:
    """Return every task name in the block, including nested blocks."""
    names: list[str] = []
    for task in typ.cast("list[dict[str, object]]", block["block"]):
        names.append(str(task.get("name", "")))
        nested = task.get("block")
        if isinstance(nested, list):
            names.extend(
                str(inner.get("name", ""))
                for inner in typ.cast("list[dict[str, object]]", nested)
            )
    return names


def _steps(block: dict[str, object]) -> list[dict[str, object]]:
    """Return the block's tasks in document order, including nested blocks."""
    steps: list[dict[str, object]] = []
    for task in typ.cast("list[dict[str, object]]", block["block"]):
        steps.append(task)
        nested = task.get("block")
        if isinstance(nested, list):
            steps.extend(typ.cast("list[dict[str, object]]", nested))
    return steps


def _removals(block: dict[str, object], path_fragment: str) -> list[dict[str, object]]:
    """Return the block's tasks that remove a path naming ``path_fragment``."""
    matches: list[dict[str, object]] = []
    for task in _steps(block):
        arguments = task.get("ansible.builtin.file")
        if not isinstance(arguments, dict):
            continue
        if arguments.get("state") != "absent":
            continue
        if path_fragment in str(arguments.get("path", "")):
            matches.append(task)
    return matches


def _assertion_requiring(
    block: dict[str, object], expression: str
) -> list[dict[str, object]]:
    """Return assertions whose ``that`` list contains ``expression``."""
    matches: list[dict[str, object]] = []
    for task in _steps(block):
        arguments = task.get("ansible.builtin.assert")
        if not isinstance(arguments, dict):
            continue
        conditions = typ.cast("list[object]", arguments.get("that", []))
        if expression in [str(condition) for condition in conditions]:
            matches.append(task)
    return matches


def test_the_transfer_block_clears_stale_fixtures_before_creating_them() -> None:
    """A leftover fixture must not be able to stand in for a transfer.

    The fixture directories sit at fixed paths, so a run that stopped before
    its `always` block leaves content behind. `copy` then finds its destination
    already equal and skips the transfer, and `fetch` finds the local copy
    already matching and never calls `fetch_file`. Content alone cannot tell
    that apart from a transfer that ran, so each fixture must be removed before
    the task that consumes it: then the first transfer in each direction has
    bytes to move whether or not an earlier run left anything behind.
    """
    block = _transfer_block()
    steps = _steps(block)
    names = [str(task.get("name", "")) for task in steps]

    for fragment, consumer in (
        ("admission_verify_transfer_root", "Create the container fixture directory"),
        (
            "admission_verify_fixture_controller",
            "Create the controller fixture directory",
        ),
    ):
        removals = _removals(block, fragment)
        assert removals, f"the transfer block must clear a stale {fragment!r} fixture"
        removal_index = steps.index(removals[0])
        consumer_index = next(
            index for index, name in enumerate(names) if consumer in name
        )
        assert removal_index < consumer_index, (
            f"{removals[0]['name']!r} must clear the stale fixture before "
            f"{consumer!r} builds a fresh one"
        )


def test_the_transfer_block_requires_the_first_transfers_to_move_bytes() -> None:
    """The first put and the first fetch must report a change.

    A content assertion cannot tell a transfer from a comparison that found the
    destination already correct, so it holds just as well when nothing moved.
    Requiring `changed` on the first attempt is what makes the pair meaningful:
    the first transfer has to carry bytes, and the identical repeat immediately
    after it must not.
    """
    block = _transfer_block()

    for register in ("admission_verify_put", "admission_verify_fetch"):
        assert _assertion_requiring(block, f"{register}.changed"), (
            f"the transfer block must require {register} to change something, "
            f"not only to carry the right content"
        )

    assert _assertion_requiring(block, "not admission_verify_repeat_put.changed"), (
        "the repeated put must remain asserted as a no-op; the pair is the point"
    )


def test_the_transfer_block_creates_and_removes_its_own_fixtures() -> None:
    """Every fixture is disposable and removed even when a check fails.

    A scenario that left fixtures behind would seed the next run's state, and
    one whose cleanup only ran on success would strand a directory in whatever
    container the failure happened in.
    """
    block = _transfer_block()
    always = typ.cast("list[dict[str, object]]", block.get("always", []))

    assert always, "the transfer block must clean up after itself"
    removals = [task for task in always if task.get("ansible.builtin.file")]
    assert len(removals) == len(always), (
        "every cleanup step must remove a path rather than leave it"
    )
    for task in removals:
        arguments = typ.cast("dict[str, object]", task["ansible.builtin.file"])
        assert arguments["state"] == "absent", (
            f"cleanup step {task['name']!r} does not remove its fixture"
        )

    # The fixtures are named by the block itself, so the container path cannot
    # silently point at a real directory.
    cleanup_paths = {
        typ.cast("dict[str, object]", task["ansible.builtin.file"])["path"]
        for task in removals
    }
    container_paths = {
        path for path in cleanup_paths if "admission_verify_transfer_root" in str(path)
    }
    assert container_paths, "the container fixture directory must be removed"
    for path in container_paths:
        assert str(path).startswith("{{ admission_verify_transfer_root"), (
            "the container fixtures must live under the block's own root"
        )

    # The controller directory and the owner's file are separate paths, so the
    # container removal cannot stand in for either: deleting one of their
    # cleanup tasks would strand a fixture that seeds the next run.
    controller_paths = {
        path
        for path in cleanup_paths
        if "admission_verify_fixture_controller" in str(path)
    }
    assert controller_paths, "the controller fixture directory must be removed"
    owner_paths = {
        path for path in cleanup_paths if "admission-verify-owner.txt" in str(path)
    }
    assert owner_paths, "the fixture the unprivileged transfer wrote must be removed"


@pytest.mark.parametrize(
    "case",
    [
        "Put the fixture with an explicit owner, group and mode",
        "Require the transfer to preserve content, ownership and mode",
        "Require the first put to transfer rather than compare",
        "Put the same fixture again",
        "Require the repeated transfer to change nothing",
        "Create the nested parent for the spaced destination",
        "Put the fixture at a path containing spaces",
        "Fetch the fixture back to the controller",
        "Require the first fetch to transfer rather than compare",
        "Require the fetch to return the same content",
        "Put the fixture under the scenario's own user context",
        "Require the unprivileged transfer to keep the caller's identity",
        "Try to transfer a missing fixture",
        "Require the missing source to be reported",
        "Remove a controller fixture left by an earlier run",
        "Remove a container fixture left by an earlier run",
    ],
)
def test_the_transfer_block_covers_each_case(case: str) -> None:
    """Each transfer case is required by name.

    Named rather than counted: a count passes when one case is swapped for
    another, and the cases here are the ones a wrong transfer path would break.
    """
    assert case in _step_names(_transfer_block()), (
        f"the transfer block must resolve the {case!r} case"
    )


def test_the_transfer_block_does_not_suppress_failures() -> None:
    """A genuine copy failure must reach the caller.

    The investigation reads transfer counts, so a suppressed failure would make
    a broken path look like a working one — the one reading that would invert
    the conclusion.
    """
    document = yaml.safe_load(VERIFY_PLAYBOOK.read_text(encoding="utf-8"))
    rendered = yaml.safe_dump(document)

    assert "ignore_errors" not in rendered, (
        "the transfer checks must not ignore errors; the refusal case is "
        "asserted through block/rescue instead"
    )
    assert "ignore_mount_errors" not in rendered, (
        "the scenario must not change the connection plugin's mount-error policy"
    )


def test_the_transfer_block_keeps_a_path_with_spaces() -> None:
    """A spaced destination is the case a naive quoting bug breaks.

    The connection plugin builds its `cp` operands from paths, so a path with a
    space is where an operand boundary can be lost.
    """
    names = _step_names(_transfer_block())
    spaced = [name for name in names if "spaces" in name]
    assert spaced, "the transfer block must exercise a destination with spaces"

    block = _transfer_block()
    rendered = yaml.safe_dump(block)
    assert "a directory" in rendered, "the spaced fixture must actually contain a space"


def test_the_controller_fixture_path_rejects_an_unset_ephemeral_directory() -> None:
    """An unset ephemeral directory must fail before the fixtures are built.

    `lookup('env', …)` returns `''` when the variable is unset, and
    `'' ~ '/admission-verify-transfers'` is an absolute path, so an
    absolute-path check alone accepts it. The removal tasks then target
    `/admission-verify-transfers` on the controller: a path outside any
    ephemeral directory, and one this block would go on to create. The
    emptiness therefore has to be rejected on the variable itself, and this
    test holds that ordering so the guard cannot drift back to a
    post-construction check that the empty value satisfies.
    """
    block = _transfer_block()
    steps = _steps(block)

    guard_index = next(
        (
            index
            for index, task in enumerate(steps)
            if "disposable controller directory" in str(task.get("name", ""))
        ),
        None,
    )
    assert guard_index is not None, (
        "the transfer block must assert the controller directory is disposable"
    )
    guard = typ.cast("dict[str, object]", steps[guard_index]["ansible.builtin.assert"])
    conditions = [
        str(condition) for condition in typ.cast("list[object]", guard["that"])
    ]
    assert "lookup('env', 'MOLECULE_EPHEMERAL_DIRECTORY') != ''" in conditions, (
        "the guard must reject an unset MOLECULE_EPHEMERAL_DIRECTORY, which the "
        "absolute-path check alone accepts"
    )

    for name in (
        "Remove a controller fixture left by an earlier run",
        "Create the controller fixture directory",
    ):
        consumer_index = next(
            index for index, task in enumerate(steps) if task.get("name") == name
        )
        assert guard_index < consumer_index, (
            f"the guard must run before {name!r} can touch the derived path"
        )


def test_the_fetch_does_not_inherit_the_plays_privilege_escalation() -> None:
    """The fetch must reach the connection plugin, not the `slurp` fallback.

    The fetch action plugin reads the file locally with `slurp` whenever become
    is active, and only calls the connection's `fetch_file` otherwise. The
    block exists to exercise that plugin's read path, so a fetch inheriting the
    play's become would measure a module transfer instead: the trace would show
    no read-direction copy at all, and the investigation would read that
    absence as the lane never fetching.
    """
    play = typ.cast(
        "dict[str, object]",
        yaml.safe_load(VERIFY_PLAYBOOK.read_text(encoding="utf-8"))[0],
    )
    assert play.get("become") is True, (
        "the play is expected to escalate, which is exactly what makes the "
        "fetch's own setting load-bearing; revisit this test if it stops"
    )

    fetches = [
        task
        for task in typ.cast("list[dict[str, object]]", _transfer_block()["block"])
        if task.get("ansible.builtin.fetch")
    ]
    assert len(fetches) == 1, (
        f"the transfer block must declare exactly one fetch, found {len(fetches)}"
    )
    assert fetches[0].get("become") is False, (
        "the fetch must disable become so the connection plugin performs it"
    )
