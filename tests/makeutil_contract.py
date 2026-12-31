"""Assertions for how a workflow provisions makeutil.

CI installs makeutil through the shared prebuilt ``install-makeutil`` action
and smoke-tests it straight away. These assertions hold both halves in one
place so the workflow contracts that call them stay small. They raise
``AssertionError`` directly because this module is a helper, not a test.

The module also checks the cache-observation step that reports the install
action's ``result`` output (``installed`` or ``cached``) in the job summary:
:func:`assert_result_observed` pins its ``always()`` condition, its
``MAKEUTIL_RESULT`` mapping and its exact script. The workflow contract tests
in ``tests/test_makeutil_ci_contract.py`` call the install, verification and
observation assertions for each workflow, and also check that the observation
step runs after the install step, since that ordering is a property of the
workflow's step list rather than of any one step.
"""

from __future__ import annotations

import re
import typing as typ

INSTALL_ACTION: typ.Final = "leynos/shared-actions/.github/actions/install-makeutil"

_VERSION_CHECK: typ.Final = (
    'test "$(makeutil --version)" = "makeutil ${INSTALLED_VERSION}"'
)


_EXPECTED_SCRIPT: typ.Final = (
    "set -euo pipefail",
    'test "$(makeutil --version)" = "makeutil ${INSTALLED_VERSION}"',
    (
        "makeutil parse Makefile | python3 -c "
        "'import json, sys; "
        'assert json.load(sys.stdin)["parse"]["status"] == "complete"\''
    ),
)


def _executable_lines(script: str) -> tuple[str, ...]:
    r"""Return the script's commands, joining continuations, dropping comments.

    A check that is commented out, or sits inside a conditional, must not count
    as a check, so the script is reduced to the lines the shell would run.

    Parameters
    ----------
    script
        The step's `run` text.

    Returns
    -------
    tuple[str, ...]
        One whitespace-normalised string per command line.

    Examples
    --------
    >>> _executable_lines("# note\nset -e\n\nfoo \\\n  bar")
    ('set -e', 'foo bar')
    """
    joined = script.replace("\\\n", " ")
    lines = (" ".join(line.split()) for line in joined.splitlines())
    return tuple(line for line in lines if line and not line.startswith("#"))


def _require(condition: object, message: str) -> None:
    """Raise ``AssertionError`` with ``message`` unless ``condition`` holds.

    Raises
    ------
    AssertionError
        If ``condition`` is falsy.
    """
    if not condition:
        raise AssertionError(message)


def assert_installation(step: dict[str, object], *, contract: str) -> None:
    """Assert that ``step`` runs the prebuilt install action, defaults only.

    A ``run`` key would mean a from-source install had crept back, and a ``with``
    key would move the version off the action's own default and digest table.

    Parameters
    ----------
    step
        The parsed workflow step that installs makeutil.
    contract
        Names the workflow and job, so a failure says where it happened.

    Notes
    -----
    Fails with AssertionError if the step does not use the pinned action,
    carries a run command, or carries a with block.

    Examples
    --------
    >>> pinned = f"{INSTALL_ACTION}@{'0' * 40}"
    >>> assert_installation({"uses": pinned}, contract="ci.yml")
    >>> assert_installation(
    ...     {"uses": pinned, "with": {"version": "0.1.0"}},
    ...     contract="ci.yml",
    ... )
    Traceback (most recent call last):
    ...
    AssertionError: ci.yml must take the action's default version
    """
    _require(
        re.fullmatch(
            re.escape(INSTALL_ACTION) + "@[0-9a-f]{40}", str(step.get("uses"))
        ),
        f"{contract} must use install-makeutil pinned to a full commit SHA",
    )
    _require("run" not in step, f"{contract} must not also run an install command")
    _require(
        "with" not in step,
        f"{contract} must take the action's default version",
    )


def assert_verification(
    install_step: dict[str, object],
    verify_step: dict[str, object],
    *,
    contract: str,
) -> None:
    """Assert the smoke step that proves the installed binary is usable.

    The install step needs an id so the verify step can read the version the
    action reports; the verify step must compare the binary's own version with
    it, require a complete parse of the repository Makefile, and name no
    literal version.

    Parameters
    ----------
    install_step
        The parsed step that installs makeutil; it must carry id makeutil.
    verify_step
        The parsed step that verifies it, with an env mapping and a run script.
    contract
        Names the workflow and job, so a failure says where it happened.

    Notes
    -----
    Fails with AssertionError if the install step has no id, the verify step's
    env or run is missing or the wrong shape, it does not read the action's
    reported version, it omits the version comparison or the complete-parse
    check, or its script contains a literal version.

    Examples
    --------
    >>> assert_verification({"id": "other"}, {}, contract="ci.yml")
    Traceback (most recent call last):
    ...
    AssertionError: ci.yml install step needs id
    """
    _require(install_step.get("id") == "makeutil", f"{contract} install step needs id")
    _assert_unconditional(install_step, label=f"{contract} install")
    _assert_unconditional(verify_step, label=f"{contract} verify")
    environment = verify_step.get("env")
    _require(
        isinstance(environment, dict)
        and environment.get("INSTALLED_VERSION")
        == "${{ steps.makeutil.outputs.version }}",
        f"{contract} must read the version the install action reports",
    )
    script = verify_step.get("run")
    _require(isinstance(script, str), f"{contract} must run a verification script")
    text = script if isinstance(script, str) else ""
    _require(
        _VERSION_CHECK in text,
        f"{contract} must compare the binary's version with the installed one",
    )
    _require(
        "makeutil parse Makefile" in text,
        f"{contract} must parse the repository Makefile",
    )
    _require(
        '["parse"]["status"] == "complete"' in text,
        f"{contract} must require a complete parse",
    )
    _require(
        _executable_lines(text) == _EXPECTED_SCRIPT,
        (
            f"{contract} must run exactly the checks it names, "
            "uncommented and unconditional"
        ),
    )
    _require(
        not re.search(r"\d+\.\d+\.\d+", text),
        f"{contract} must compare versions, never name one",
    )


def _assert_unconditional(step: dict[str, object], *, label: str) -> None:
    """Assert `step` always runs and its failure fails the job.

    An `if` condition could skip the step and `continue-on-error` could swallow
    its failure, so either would leave a green job over an unverified binary.

    Examples
    --------
    >>> _assert_unconditional({"name": "x"}, label="ci.yml verify")
    """
    _require(
        not {"if", "continue-on-error"} & step.keys(),
        f"{label} step must run unconditionally and fail the job",
    )


def assert_verification_follows_install(
    steps: list[dict[str, object]], *, contract: str
) -> None:
    """Assert the verify step directly follows the install step.

    Parameters
    ----------
    steps
        The job's parsed steps, in order.
    contract
        Names the workflow and job, so a failure says where it happened.

    Notes
    -----
    Fails with AssertionError if the step after "Install makeutil" is not
    "Verify makeutil".

    Examples
    --------
    >>> assert_verification_follows_install(
    ...     [{"name": "Install makeutil"}, {"name": "Verify makeutil"}],
    ...     contract="ci.yml",
    ... )
    >>> assert_verification_follows_install(  # doctest: +IGNORE_EXCEPTION_DETAIL
    ...     [{"name": "Install makeutil"}], contract="ci.yml"
    ... )
    Traceback (most recent call last):
    ...
    AssertionError: ci.yml must verify makeutil right after installing it
    """
    names = [step.get("name") for step in steps]
    _require("Install makeutil" in names, f"{contract} must have an install step")
    following = names[names.index("Install makeutil") + 1 :][:1]
    _require(
        following == ["Verify makeutil"],
        f"{contract} must verify makeutil right after installing it",
    )


_EXPECTED_OBSERVATION_SCRIPT: typ.Final = (
    "{",
    'printf "### Cache observations\\n\\n"',
    'printf -- "- makeutil result: \\`%s\\`\\n" "${MAKEUTIL_RESULT:-unset}"',
    (
        'printf -- "- ansible tooling hit: \\`%s\\`\\n"'
        ' "${ANSIBLE_TOOLS_CACHE_HIT:-unset}"'
    ),
    'printf -- "- gate uv store hit: \\`%s\\`\\n" "${GATE_UV_CACHE_HIT:-unset}"',
    (
        'printf -- "- gate uv store size: \\`%s\\`\\n"'
        " \"$(du -sh .uv-cache 2>/dev/null || printf 'absent')\""
    ),
    'printf -- "- disk: \\`%s\\`\\n" "$(df -h --output=used,avail / | tail -1)"',
    '} >> "$GITHUB_STEP_SUMMARY"',
)


def assert_result_observed(step: dict[str, object], *, contract: str) -> None:
    r"""Assert the cache-observation step records the install action's result.

    The job summary is the only place a reader sees whether makeutil was
    `installed` or `cached`, so the step must read the action's `result` output
    through `MAKEUTIL_RESULT`, run even after a failure, and run exactly the
    expected straight-line script, so no `if`, `exit` or uncalled function can
    make the result line unreachable.

    Parameters
    ----------
    step
        The parsed "Record cache observations" step.
    contract
        Names the workflow and job, so a failure says where it happened.

    Notes
    -----
    Fails with `AssertionError` if the step is not `if: always()`, does not map
    `MAKEUTIL_RESULT` from `steps.makeutil.outputs.result`, or runs a script
    that differs from the expected command sequence.

    Examples
    --------
    >>> assert_result_observed(  # doctest: +IGNORE_EXCEPTION_DETAIL
    ...     {"if": "always()", "env": {}}, contract="lint-test"
    ... )
    Traceback (most recent call last):
    ...
    AssertionError: lint-test cache observations must read the install result
    """
    _require(
        step.get("if") == "always()",
        f"{contract} cache observations must run even after a failure",
    )
    environment = step.get("env")
    _require(
        isinstance(environment, dict)
        and environment.get("MAKEUTIL_RESULT")
        == "${{ steps.makeutil.outputs.result }}",
        f"{contract} cache observations must read the install result",
    )
    script = step.get("run")
    lines = _executable_lines(script) if isinstance(script, str) else ()
    _require(
        lines == _EXPECTED_OBSERVATION_SCRIPT,
        f"{contract} cache observations must run exactly the expected commands,"
        " so no control flow can leave the makeutil result unprinted",
    )
