"""Tests for shared Ansible test helpers."""

from ansible_test_utils import flatten_tasks


def test_flatten_tasks_treats_null_nested_task_lists_as_empty() -> None:
    """Explicit YAML null values for block keys should not recurse as None."""
    tasks = [
        {
            "name": "Parent",
            "block": None,
            "rescue": [{"name": "Rescue"}],
            "always": None,
        }
    ]

    actual = flatten_tasks(tasks)
    expected = [tasks[0], {"name": "Rescue"}]

    assert actual == expected, (
        "flatten_tasks should preserve the parent task and include rescue tasks; "
        f"expected {expected!r}, got {actual!r}"
    )
