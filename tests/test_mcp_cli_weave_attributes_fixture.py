"""Contracts for the mcp_cli fixture's global Weave attributes.

The scenario proves the role migrates the pre-``v0.5.1`` global activation in
``/root/.config/git/attributes`` to the managed user-wide enrolment block. The
fixture seeds the legacy activation twice — once under intact Ansible markers
and once with the markers dropped — so these tests pin the seeded shape, the
role defaults it must agree with, the converged content the verify play
expects and the repair it exercises. The batched observer that resolves every
seeded repository is covered by ``test_mcp_cli_weave_observer``, and the
structured Cargo command log by ``test_mcp_cli_weave_fixture``.
"""

from __future__ import annotations

import re
import typing as typ
from pathlib import Path

from jinja2 import Environment, StrictUndefined
from test_yaml_task_utils import (
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
    play_tasks,
    task_module,
    task_module_str,
)

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = (
    ROOT / "ansible/ansible_collections/df12/workstation/roles/mcp_cli/molecule/rocky10"
)
PREPARE = SCENARIO / "prepare.yml"
VERIFY_WEAVE = SCENARIO / "verify-weave.yml"
VERIFY = SCENARIO / "verify.yml"
WEAVE_DEFAULTS = (
    ROOT / "ansible/ansible_collections/df12/workstation/roles/weave/defaults/main.yml"
)
SEED_ATTRIBUTES_TASK = "Seed the legacy global Weave attributes and operator lines"
SURVIVING_ATTRIBUTES_TASK = (
    "Assert the global attributes hold operator lines and the enrolment block"
)
ENROLLED_ASSERT_TASK = "Assert only reviewed source types are enrolled globally"
REPAIR_PLAY = "Verify the user-wide Weave enrolment is repaired and enforced"
BEGIN_MARKER = "# BEGIN ANSIBLE MANAGED BLOCK - weave merge driver"
END_MARKER = "# END ANSIBLE MANAGED BLOCK - weave merge driver"
ENROLMENT_BEGIN = "# BEGIN ANSIBLE MANAGED BLOCK - weave user-wide enrolment"
ENROLMENT_END = "# END ANSIBLE MANAGED BLOCK - weave user-wide enrolment"
ACTIVATION_LINE = re.compile(r"^\*\.(?P<extension>\S+) merge=weave$")
# A driver the operator named after Weave's, on the same ``*.txt`` glob as the
# ordinary operator line above it. The residual check matches a complete
# ``merge=weave`` attribute token rather than a name prefix, so this line
# survives the migration and is not counted as Weave enrolment.
NEAR_MATCH_LINE = "*.txt merge=weave-custom"
ACTIVATION_PATTERN = r"(^|[ \t])merge=weave([ \t]|$)"
PROBE_TASK = "Assert every enrolled extension resolves to the Weave driver"
OPERATOR_LINES = ("*.txt text eol=lf", "*.bin binary", NEAR_MATCH_LINE)


def assertion_text(path: Path, task_name: str) -> str:
    """Return the joined assertion expressions of an assert task."""
    task = find_yaml_task(play_tasks(path), task_name)
    config = task_module(task, "ansible.builtin.assert")
    return " ".join(typ.cast("list[str]", config["that"]))


def fixture_variables(task: dict[str, object]) -> dict[str, object]:
    """Return the local variables a fixture task defines for itself."""
    variables = task.get("vars")
    assert isinstance(variables, dict), (
        f"task {task.get('name')!r} must define the variables it renders with"
    )
    return typ.cast("dict[str, object]", variables)


def _render(template: str, variables: dict[str, object]) -> str:
    """Render a fixture template with the variables the fixture supplies."""
    # ``keep_trailing_newline`` mirrors the ``preserve_trailing_newlines``
    # behaviour Ansible's templar applies to module arguments. Without it the
    # rendered file would appear to lose its final newline, and the
    # byte-for-byte comparison against the verifier's expectation would fail
    # for the wrong reason.
    environment = Environment(
        undefined=StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
    )
    return environment.from_string(template).render(**variables)


def _seeded_attributes() -> str:
    """Return the global attributes file the scenario seeds, fully rendered."""
    task = find_yaml_task(play_tasks(PREPARE), SEED_ATTRIBUTES_TASK)
    content = task_module_str(task, "ansible.builtin.copy", "content")
    return _render(content, fixture_variables(task))


def _split_managed_block(content: str) -> tuple[list[str], list[str]]:
    """Split rendered attributes into the managed block and every other line."""
    lines = content.splitlines()
    assert lines.count(BEGIN_MARKER) == 1 and lines.count(END_MARKER) == 1, (
        "the fixture must seed exactly one marker-delimited block"
    )
    start = lines.index(BEGIN_MARKER)
    end = lines.index(END_MARKER)
    assert start < end, "the fixture's managed block must be well formed"
    return lines[start + 1 : end], lines[:start] + lines[end + 1 :]


def _activation_extensions(lines: list[str]) -> list[str]:
    """Return, in file order, the extensions *lines* route through Weave."""
    return [
        match.group("extension")
        for match in (ACTIVATION_LINE.match(line) for line in lines)
        if match is not None
    ]


def role_legacy_extensions() -> list[str]:
    """Return the extensions the role removes from the global attributes."""
    extensions = load_yaml_mapping(WEAVE_DEFAULTS)["weave_legacy_merge_extensions"]
    assert isinstance(extensions, list), (
        "the role must declare the legacy activation it removes"
    )
    return typ.cast("list[str]", extensions)


def role_enrolled_extensions() -> list[str]:
    """Return the extensions the role enrols user-wide by default."""
    extensions = load_yaml_mapping(WEAVE_DEFAULTS)["weave_global_merge_extensions"]
    assert isinstance(extensions, list), "the role must declare its enrolment"
    return typ.cast("list[str]", extensions)


def _without_legacy_block(lines: list[str]) -> list[str]:
    """Return *lines* without the marked legacy block, markers included."""
    stripped = [line.rstrip("\n") for line in lines]
    start = stripped.index(BEGIN_MARKER)
    end = stripped.index(END_MARKER)
    return lines[:start] + lines[end + 1 :]


def _converged_content(content: str) -> str:
    """Return, byte-for-byte, the file a correct converge leaves behind."""
    enrolled = role_enrolled_extensions()
    kept = [
        line
        for line in _without_legacy_block(content.splitlines(keepends=True))
        if (match := ACTIVATION_LINE.match(line.rstrip("\n"))) is None
        or match.group("extension") in enrolled
    ]
    block = [ENROLMENT_BEGIN, *(f"*.{e} merge=weave" for e in enrolled), ENROLMENT_END]
    return "".join(kept) + "\n".join(block) + "\n"


def test_weave_fixture_seeds_marked_and_markerless_activation() -> None:
    """Reproduce both host states: intact markers, and markers dropped."""
    block, outside = _split_managed_block(_seeded_attributes())
    assert _activation_extensions(block), (
        "the marked block must seed the historical global activation"
    )
    assert _activation_extensions(outside) == _activation_extensions(block) * 2, (
        "two markerless copies must repeat the activation outside any managed block"
    )
    assert all(line in outside for line in OPERATOR_LINES), (
        "operator-owned lines must bracket the seeded activation"
    )


def test_weave_fixture_activation_matches_the_role_defaults() -> None:
    """The fixture is an independent oracle for the role's extension list."""
    block, outside = _split_managed_block(_seeded_attributes())
    extensions = role_legacy_extensions()
    assert _activation_extensions(block) == extensions, (
        "the marked block must seed exactly the extensions the role removes"
    )
    assert _activation_extensions(outside) == extensions * 2, (
        "both markerless copies must seed exactly the extensions the role removes"
    )


def test_verify_weave_expects_exactly_the_converged_lines() -> None:
    """The verifier's expectation must match what a correct converge writes."""
    task = find_yaml_task(play_tasks(VERIFY_WEAVE), SURVIVING_ATTRIBUTES_TASK)
    expected = fixture_variables(task).get("mcp_cli_weave_expected_attributes")
    assert isinstance(expected, str), (
        "the converged-attributes assertion must expect literal file content"
    )
    assert expected == _converged_content(_seeded_attributes()), (
        "the verifier must expect byte-for-byte what the converge leaves behind"
    )
    active = {
        line for line in expected.splitlines() if re.search(ACTIVATION_PATTERN, line)
    }
    assert active == {f"*.{e} merge=weave" for e in role_enrolled_extensions()}, (
        f"the converged file must enrol exactly the role defaults: {sorted(active)}"
    )


def test_weave_fixture_seeds_the_operator_near_match_it_must_preserve() -> None:
    """The seed and the expectation must both carry the operator's near-match."""
    block, outside = _split_managed_block(_seeded_attributes())
    assert NEAR_MATCH_LINE in outside, (
        "the fixture must seed the operator's near-match outside every managed block"
    )
    assert NEAR_MATCH_LINE not in block, (
        "the near-match belongs to the operator, not to the removable activation"
    )
    task = find_yaml_task(play_tasks(VERIFY_WEAVE), SURVIVING_ATTRIBUTES_TASK)
    expected = fixture_variables(task).get("mcp_cli_weave_expected_attributes")
    assert isinstance(expected, str), (
        "the surviving-attributes assertion must expect literal file content"
    )
    assert NEAR_MATCH_LINE in expected, (
        "the verifier must require the operator's near-match to survive verbatim"
    )


def test_activation_pattern_spares_another_driver_named_after_weave() -> None:
    """The residual check must match ``merge=weave``, not a name prefix."""
    assert re.search(ACTIVATION_PATTERN, NEAR_MATCH_LINE) is None, (
        "another driver's activation must not be reported as Weave's"
    )
    assert re.search(ACTIVATION_PATTERN, "*.rs merge=weave") is not None, (
        "the Weave driver's own activation must still be reported"
    )


def test_verify_weave_asserts_only_enrolled_global_activation() -> None:
    """Enrolment beyond the reviewed types must fail the scenario."""
    task = find_yaml_task(play_tasks(VERIFY_WEAVE), ENROLLED_ASSERT_TASK)
    variables = fixture_variables(task)
    assert variables["mcp_cli_weave_enrolled_lines"] == [
        f"*.{e} merge=weave" for e in role_enrolled_extensions()
    ], "the verifier must expect exactly the role's default enrolment"
    check = " ".join(
        [str(value) for value in variables.values()]
        + [assertion_text(VERIFY_WEAVE, ENROLLED_ASSERT_TASK)]
    )
    required = (ACTIVATION_PATTERN, "length > 0", "difference", r"'^[ \t]*#'")
    missing = [fragment for fragment in required if fragment not in check]
    assert not missing, f"the enrolment check is missing {missing}"


def test_verify_repairs_a_hand_removed_block_and_rejects_overrides() -> None:
    """The scenario must prove repair and enforcement, not just the first write."""
    play = next(
        play for play in load_yaml_tasks(VERIFY) if play.get("name") == REPAIR_PLAY
    )
    tasks = typ.cast("list[dict[str, object]]", play["tasks"])
    text = str(tasks)
    assert play["vars"] == {
        "mcp_cli_weave_attributes_path": "/root/.config/git/attributes",
        "mcp_cli_weave_marker": ENROLMENT_BEGIN.replace("BEGIN", "{mark}"),
    }, "the repair play must remove the role's own enrolment block"
    for fragment in (
        "'state': 'absent'",
        "'name': 'df12.workstation.weave'",
        "*.rs -merge",
        PROBE_TASK,
        "rescue",
    ):
        assert fragment in text, f"the repair play must exercise {fragment!r}"
