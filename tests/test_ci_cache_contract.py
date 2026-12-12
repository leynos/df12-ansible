"""Contract tests for CI action pins, cache ownership, and tool installs.

Three families live here. Action references must pin a full commit SHA, and
every reference to the cache action must agree on one SHA, because Ubicloud's
transparent cache only intercepts a known version and a partial repin is
invisible otherwise. Cache steps must have one owner per path and save only
from the trusted branch, guarded on the event as well as the ref. And no step
may build a tool from source or install one unpinned; Makeutil arrives as a
prebuilt release through the shared install action, which owns its own cache.

See docs/developers-guide.md, "Continuous integration".
"""

from __future__ import annotations

import re
import shlex
import typing as typ

import pytest
from ci_workflow_jobs import JobRecord, StepRecord, job_records
from ci_workflow_judgements import action_coordinate, collapse_condition
from ci_workflow_reader import repository_documents

if typ.TYPE_CHECKING:
    import collections.abc as cabc

SHA_PATTERN: typ.Final = re.compile(r"^[0-9a-f]{40}$")
ENVIRONMENT_ASSIGNMENT: typ.Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*", re.DOTALL)
CACHE_COORDINATES: typ.Final = (
    "actions/cache",
    "actions/cache/restore",
    "actions/cache/save",
)
RESTORE_COORDINATE: typ.Final = "actions/cache/restore"
SAVE_COORDINATE: typ.Final = "actions/cache/save"

# Cargo options that consume the token after them. An unknown value-taking
# option would leave its value looking like a crate name, which fails the
# comparison loudly rather than letting an unreviewed crate through.
CARGO_VALUE_OPTIONS: typ.Final = frozenset({
    "--git",
    "--rev",
    "--branch",
    "--tag",
    "--path",
    "--root",
    "--version",
    "--features",
    "--profile",
    "--target",
    "--index",
    "--registry",
    "--bin",
    "--example",
    "-j",
})


def _case_id(value: object) -> str:
    """Render one parametrized case identifier."""
    if isinstance(value, tuple):
        return "-".join(str(item) for item in value)
    return str(value)


def _steps_using(job: JobRecord, coordinate: str) -> tuple[StepRecord, ...]:
    """Return the job's steps that use one action, matched whole."""
    return tuple(
        step
        for step in job.steps
        if step.uses is not None and action_coordinate(step.uses)[0] == coordinate
    )


def _paths(step: StepRecord) -> frozenset[str]:
    """Return the set of paths a cache step declares."""
    value = step.with_values.get("path")
    assert isinstance(value, str), f"cache step {step.name!r} must declare paths"
    return frozenset(line.strip() for line in value.splitlines() if line.strip())


def _cache_key(step: StepRecord) -> str:
    """Return the key a cache step declares."""
    value = step.with_values.get("key")
    assert isinstance(value, str), f"cache step {step.name!r} must declare a key"
    return value


def _run_lines(job: JobRecord) -> tuple[tuple[StepRecord, str], ...]:
    """Return every logical command line in the job, joining continuations."""
    collected: list[tuple[StepRecord, str]] = []
    for step in job.steps:
        if step.run is None:
            continue
        joined = step.run.replace("\\\n", " ")
        collected.extend(
            (step, line.strip())
            for line in joined.splitlines()
            if line.strip() and not line.strip().startswith("#")
        )
    return tuple(collected)


def _split(line: str) -> list[str]:
    """Split one command line into tokens, refusing a line it cannot read."""
    try:
        return shlex.split(line)
    except ValueError as error:  # pragma: no cover - a malformed CI line
        message = f"cannot tokenize CI command line {line!r}: {error}"
        raise AssertionError(message) from error


def _without_environment_prefix(tokens: list[str]) -> list[str]:
    """Drop the ``VAR=value`` assignments that may precede a command."""
    index = 0
    while index < len(tokens) and ENVIRONMENT_ASSIGNMENT.fullmatch(tokens[index]):
        index += 1
    return tokens[index:]


def _positional_tokens(
    arguments: cabc.Sequence[str], value_options: cabc.Container[str]
) -> tuple[str, ...]:
    """Collect the non-option tokens, skipping the values options consume."""
    collected: list[str] = []
    skip_next = False
    for token in arguments:
        if skip_next:
            skip_next = False
        elif token in value_options:
            skip_next = True
        elif not token.startswith("-"):
            collected.append(token)
    return tuple(collected)


def _cargo_install_arguments(line: str) -> tuple[str, ...] | None:
    """Return the arguments following ``cargo install``, or ``None``."""
    tokens = _without_environment_prefix(_split(line))
    if not tokens or tokens[0] != "cargo":
        return None
    remainder = tokens[1:]
    if remainder and remainder[0].startswith("+"):
        remainder = remainder[1:]
    if not remainder or remainder[0] != "install":
        return None
    return tuple(remainder[1:])


def _cargo_install_crates(line: str) -> tuple[str, ...]:
    """Return the crate names a ``cargo install`` line names, or an empty tuple.

    Every non-option token is collected and compared exactly. Skipping by token
    shape lets ``cargo install --version X <crate>`` through, and a prefix
    comparison conflates ``<crate>`` with ``<crate>-extra``.
    """
    arguments = _cargo_install_arguments(line)
    if arguments is None:
        return ()
    return _positional_tokens(arguments, CARGO_VALUE_OPTIONS)


@pytest.mark.parametrize(
    "record",
    job_records(repository_documents()),
    ids=lambda record: _case_id(record.coordinate),
)
def test_every_action_reference_pins_a_commit(record: JobRecord) -> None:
    """Every ``uses`` value pins a 40-character lowercase commit SHA.

    The ref's shape is asserted, not its value: Dependabot owns the pins and
    every forward bump would fail a pinned expectation.
    """
    unpinned = [
        (step.name, step.uses)
        for step in record.steps
        if step.uses is not None
        and not SHA_PATTERN.fullmatch(action_coordinate(step.uses)[1])
    ]
    assert not unpinned, (
        f"{record.workflow}:{record.job_id} references actions by tag or "
        f"branch: {unpinned}"
    )


def test_cache_action_references_agree_on_one_commit() -> None:
    """Every reference to the cache action carries the same SHA.

    Ubicloud's transparent cache intercepts a known version of this action, so
    a partial repin would send one lane's traffic to GitHub's cache instead
    while every other assertion stayed green.
    """
    refs = {
        action_coordinate(step.uses)[1]
        for record in job_records(repository_documents())
        for step in record.steps
        if step.uses is not None
        and action_coordinate(step.uses)[0] in CACHE_COORDINATES
    }
    assert refs, "the workflows must reference the cache action at least once"
    assert len(refs) == 1, f"cache action pins disagree: {sorted(refs)}"


@pytest.mark.parametrize(
    "record",
    job_records(repository_documents()),
    ids=lambda record: _case_id(record.coordinate),
)
def test_cache_restores_own_disjoint_paths(record: JobRecord) -> None:
    """No two restore steps in a job claim the same path.

    Two owners for one path race on save and make a miss unexplainable.
    """
    seen: dict[str, str | None] = {}
    for step in _steps_using(record, RESTORE_COORDINATE):
        for path in _paths(step):
            assert path not in seen, (
                f"{record.workflow}:{record.job_id}: {path!r} is claimed by "
                f"both {seen[path]!r} and {step.name!r}"
            )
            seen[path] = step.name


@pytest.mark.parametrize(
    "record",
    job_records(repository_documents()),
    ids=lambda record: _case_id(record.coordinate),
)
def test_every_save_matches_a_restore(record: JobRecord) -> None:
    """Each save names one restore's key and paths, and follows it."""
    restores = _steps_using(record, RESTORE_COORDINATE)
    for save in _steps_using(record, SAVE_COORDINATE):
        matching = [step for step in restores if _cache_key(step) == _cache_key(save)]
        assert len(matching) == 1, (
            f"{record.workflow}:{record.job_id}: save step {save.name!r} must "
            f"share its key with exactly one restore step; found {len(matching)}"
        )
        restore = matching[0]
        assert _paths(save) == _paths(restore), (
            f"{record.workflow}:{record.job_id}: {save.name!r} and "
            f"{restore.name!r} must own the same paths"
        )
        assert restore.index < save.index, (
            f"{record.workflow}:{record.job_id}: {restore.name!r} must precede "
            f"{save.name!r}"
        )


@pytest.mark.parametrize(
    "record",
    job_records(repository_documents()),
    ids=lambda record: _case_id(record.coordinate),
)
def test_saves_are_guarded_on_the_event_and_the_branch(record: JobRecord) -> None:
    """Each save runs only on a push to main, and only after a miss.

    ``github.ref`` reads ``refs/heads/main`` for a ``workflow_dispatch``
    against main exactly as for a push, so a guard written on the ref alone is
    reachable from a measurement dispatch and would churn the trusted
    generation. The condition is pinned verbatim, with whitespace collapsed so
    a folded scalar is the same expression reformatted.
    """
    restores = _steps_using(record, RESTORE_COORDINATE)
    for save in _steps_using(record, SAVE_COORDINATE):
        restore = next(
            step for step in restores if _cache_key(step) == _cache_key(save)
        )
        expected = (
            "github.event_name == 'push' && github.ref == 'refs/heads/main' && "
            f"steps.{restore.identifier}.outputs.cache-hit != 'true'"
        )
        assert save.has_condition, f"{save.name!r} must carry a save guard"
        assert collapse_condition(save.condition) == expected, (
            f"{record.workflow}:{record.job_id}: {save.name!r} guard must read "
            f"{expected!r}, got {collapse_condition(save.condition)!r}"
        )


@pytest.mark.parametrize(
    ("line", "is_install"),
    [
        ("cargo install --locked ripgrep", True),
        ("cargo install --path .", True),
        ("cargo +nightly install --git https://example.invalid/x --rev abc", True),
        ("cargo build --release", False),
        ("cargo binstall --no-confirm ripgrep", False),
    ],
)
def test_a_cargo_install_is_recognised_with_or_without_a_crate_name(
    line: str, *, is_install: bool
) -> None:
    """``cargo install --path .`` names no crate but is still a source build."""
    assert (_cargo_install_arguments(line) is not None) is is_install, (
        f"{line!r} must {'be' if is_install else 'not be'} read as a cargo install"
    )


def test_ci_builds_nothing_from_source() -> None:
    """``cargo install`` appears nowhere in CI.

    Makeutil was the one documented source build. It now comes from a prebuilt
    release through the shared install action, so any ``cargo install`` line is
    a new source build that needs its own decision, not a quiet exception.
    """
    observed = [
        (record.coordinate, step.name, crates)
        for record in job_records(repository_documents())
        for step, line in _run_lines(record)
        for crates in (_cargo_install_arguments(line),)
        if crates is not None
    ]
    assert observed == [], f"expected no source build in CI, found {observed}"


# Options whose value is not a package specification.
UV_NON_SPEC_OPTIONS: typ.Final = frozenset({
    "--python",
    "--index",
    "--index-url",
    "--extra-index-url",
    "--constraint",
})


def _unpinned_uv_specs(tokens: list[str]) -> list[str]:
    """Return the ``uv tool install`` package specs that name no exact version."""
    specs = _positional_tokens(tokens[3:], UV_NON_SPEC_OPTIONS)
    return [spec for spec in specs if "==" not in spec]


def _unpinned_npm_packages(tokens: list[str]) -> list[str]:
    """Return the globally installed npm packages that name no version."""
    return [
        token for token in tokens[2:] if not token.startswith("-") and "@" not in token
    ]


@pytest.mark.parametrize(
    "record",
    job_records(repository_documents()),
    ids=lambda record: _case_id(record.coordinate),
)
def test_registry_tool_installs_name_a_version(record: JobRecord) -> None:
    """Every ``uv tool install`` and ``npm install -g`` names a version.

    An unpinned linter moves under the gate without a commit, which is how
    several repositories' trunks went red on an upstream release.
    """
    unpinned: list[str] = []
    for _step, line in _run_lines(record):
        tokens = _without_environment_prefix(_split(line))
        if tokens[:3] == ["uv", "tool", "install"]:
            unpinned.extend(_unpinned_uv_specs(tokens))
        if tokens[:2] == ["npm", "install"] and "-g" in tokens:
            unpinned.extend(_unpinned_npm_packages(tokens))
    assert not unpinned, (
        f"{record.workflow}:{record.job_id} installs tools without a version: "
        f"{unpinned}"
    )
