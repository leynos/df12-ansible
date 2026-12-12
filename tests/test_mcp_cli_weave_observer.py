"""Contracts for the batched Weave attribute observer in the mcp_cli scenario.

The Rocky 10 scenario asks one ``df12.agent_configs.git_attribute_info``
call to resolve the effective ``merge`` attribute for sixteen repository and
path cases, then compares the complete observation list with literal
expectations held in the play. These tests pin that query shape, the expected
records and the guarantee that the scenario no longer shells out to
``git check-attr`` once per path. The seeded attributes and the converged file
are covered by ``test_mcp_cli_weave_attributes_fixture``.
"""

from __future__ import annotations

import typing as typ

from test_mcp_cli_weave_attributes_fixture import (
    PREPARE,
    VERIFY_WEAVE,
    fixture_variables,
    role_enrolled_extensions,
)
from test_yaml_task_utils import YamlTask, find_yaml_task, play_tasks, task_module
from yaml_task_modules import iter_task_modules

CONTAINER_TMP = "/tmp"  # ruff: ignore[hardcoded-temp-file] - path inside the Molecule container, not host temp-file use.
OBSERVER_TASK = (
    "Resolve effective merge attributes in ordinary and bypassing repositories"
)
OBSERVATIONS_ASSERT_TASK = (
    "Assert every effective merge attribute matches the seeded fixture"
)
OBSERVER_MODULE = "df12.agent_configs.git_attribute_info"
EXPECTED_ATTRIBUTES_VAR = "mcp_cli_weave_expected_merge_attributes"
EXPECTED_CASE_COUNT = 16
BYPASS_TASK = "Bypass user-wide enrolment through repository attributes"
OBSERVATIONS_REGISTER = "mcp_cli_weave_observed_attributes"
# The whole comparison is pinned, operator included. Checking only that both
# variable names appear would pass an inverted ``!=``, which would accept a
# differing observation and reject a correct one.
EXPECTED_OBSERVATION_ASSERTION = (
    f"{OBSERVATIONS_REGISTER}.observations == {EXPECTED_ATTRIBUTES_VAR}"
)


def observer_task() -> YamlTask:
    """Return the task that batches every merge-attribute observation."""
    return find_yaml_task(play_tasks(VERIFY_WEAVE), OBSERVER_TASK)


def observed_queries() -> list[dict[str, object]]:
    """Return the query groups the observer task submits."""
    queries = task_module(observer_task(), OBSERVER_MODULE).get("queries")
    assert isinstance(queries, list), "the observer must submit structured query groups"
    return typ.cast("list[dict[str, object]]", queries)


def expected_rows() -> list[dict[str, str]]:
    """Return the literal observation records the verifier compares against."""
    task = find_yaml_task(play_tasks(VERIFY_WEAVE), OBSERVATIONS_ASSERT_TASK)
    rows = fixture_variables(task).get(EXPECTED_ATTRIBUTES_VAR)
    assert isinstance(rows, list), (
        "the verifier must keep its expectations as literal observation records"
    )
    return typ.cast("list[dict[str, str]]", rows)


def effective_expectations() -> dict[tuple[str, str], str]:
    """Return the verifier's expected merge attribute per query and path."""
    return {(row["query"], row["path"]): row["value"] for row in expected_rows()}


def test_verify_weave_requests_every_expected_identity_once() -> None:
    """The batched query must cover exactly the asserted sixteen cases."""
    requested = [
        (typ.cast("str", query["id"]), path)
        for query in observed_queries()
        for path in typ.cast("list[str]", query["paths"])
    ]
    expected = [(row["query"], row["path"]) for row in expected_rows()]
    assert len(requested) == len(set(requested)), (
        "no repository and path pair may be requested twice"
    )
    assert requested == expected, (
        "the observer must request the asserted identities in the asserted order"
    )
    assert len(expected) == EXPECTED_CASE_COUNT, (
        f"the scenario must compare all {EXPECTED_CASE_COUNT} cases"
    )


def test_verify_weave_keeps_expectations_outside_the_observer() -> None:
    """Expected states and values belong to the assertion, not the observer."""
    assert "vars" not in observer_task(), (
        "the observer task must not carry the expectations it is judged against"
    )
    rows = expected_rows()
    assert all(row["attribute"] == "merge" for row in rows), (
        "every case must resolve the merge attribute"
    )
    mismatched = [
        row
        for row in rows
        if (row["state"] == "unspecified") != (row["value"] == "unspecified")
    ]
    assert not mismatched, f"named states must carry the same raw value: {mismatched}"
    repositories = {
        typ.cast("str", query["id"]): typ.cast("str", query["repository"])
        for query in observed_queries()
    }
    assert all(row["repository"] == repositories[row["query"]] for row in rows), (
        "each expected record must name its query's repository"
    )


def test_verify_weave_compares_every_observation_in_one_assertion() -> None:
    """One unlooped equality assertion compares the complete observation list."""
    task = find_yaml_task(play_tasks(VERIFY_WEAVE), OBSERVATIONS_ASSERT_TASK)
    assert "loop" not in task, "the comparison must not run once per case"
    config = task_module(task, "ansible.builtin.assert")
    clauses = typ.cast("list[str]", config["that"])
    assert len(clauses) == 1, "the whole list must be compared by one clause"
    assert " ".join(clauses) == EXPECTED_OBSERVATION_ASSERTION, (
        "the assertion must compare observations for equality, not inequality "
        "or a subset"
    )


def test_verify_weave_uses_one_observer_and_no_per_path_git() -> None:
    """Attribute resolution must not shell out once per requested path."""
    modules = list(iter_task_modules(play_tasks(VERIFY_WEAVE)))
    observers = [task for module, task in modules if module == OBSERVER_MODULE]
    assert len(observers) == 1, (
        "the scenario must resolve every attribute through one observer call"
    )
    iterations = [
        key
        for task in observers
        for key in task
        if key == "loop" or key.startswith("with_")
    ]
    assert not iterations, (
        f"the observer must batch the request, not iterate over it: {iterations}"
    )
    direct = [
        task
        for module, task in modules
        if module == "ansible.builtin.command" and "check-attr" in str(task)
    ]
    assert not direct, "no task may invoke git check-attr directly"


def test_verify_weave_resolves_enrolled_and_refused_types() -> None:
    """Every enrolled type selects Weave; data, Markdown and locks do not."""
    expected = effective_expectations()
    for extension in role_enrolled_extensions():
        assert expected.get(("ordinary", f"test.{extension}")) == "weave", (
            f"an ordinary repository must resolve *.{extension} to Weave"
        )
    for path in ("config.toml", "config.json", "config.yaml", "guide.md", "Cargo.lock"):
        assert expected.get(("ordinary", path)) == "unspecified", (
            f"{path} must not be enrolled user-wide"
        )


def test_verify_weave_resolves_both_repository_bypasses() -> None:
    """Repository attributes must override enrolment for bypassed paths only."""
    task = find_yaml_task(play_tasks(PREPARE), BYPASS_TASK)
    seeded = {
        row["dest"]: row["content"]
        for row in typ.cast("list[dict[str, str]]", task["loop"])
    }
    assert seeded == {
        f"{CONTAINER_TMP}/weave-bypassed-info/.git/info/attributes": "*.rs !merge\n",
        f"{CONTAINER_TMP}/weave-bypassed-text/.gitattributes": "*.rs merge=text\n",
    }, "the fixture must seed both documented repository bypasses"
    expected = effective_expectations()
    assert expected["bypassed-info", "test.rs"] == "unspecified", (
        "a local !merge must leave the merge attribute unspecified"
    )
    assert expected["bypassed-text", "test.rs"] == "text", (
        "a committed merge=text must select Git's built-in text driver"
    )
    assert expected["bypassed-info", "test.py"] == "weave", (
        "a bypass must not disable enrolment for other types"
    )
