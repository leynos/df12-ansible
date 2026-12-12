"""Read the production admission task names the oracle compares.

A renamed production task must fail the comparison as ``production_drift``
rather than letting a stale expectation pass.
"""

from __future__ import annotations

import functools
import typing as typ

import yaml
from admission_package_install import ADMISSION_ROLE
from admission_transition_mismatch import MismatchKind, fail
from admission_transition_oracle_events import (
    TASK_ADOPTION_REQUIRE,
    TASK_CLEAR_MARKER,
    TASK_CONFIG_WRITE,
    TASK_MARKER_WRITE,
    TASK_RETIRE,
)
from admission_transition_types import (
    TASK_INSTALL,
    TASK_RESTART,
    TASK_VERIFY_HEALTHY,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def require_production_tasks() -> None:
    """Reject a stale oracle when a production task name has moved."""
    missing = sorted(set(_required_tasks()) - _production_task_names())
    if missing:
        fail(
            MismatchKind.PRODUCTION_DRIFT,
            f"production tasks no longer exist: {missing}",
        )


def _required_tasks() -> cabc.Iterator[str]:
    """Yield the production task names the oracle compares.

    Yields
    ------
    str
        Required task names.
    """
    yield from (
        TASK_INSTALL,
        TASK_RESTART,
        TASK_VERIFY_HEALTHY,
        TASK_MARKER_WRITE,
        TASK_CONFIG_WRITE,
        TASK_CLEAR_MARKER,
        TASK_RETIRE,
        TASK_ADOPTION_REQUIRE,
    )


@functools.lru_cache(maxsize=1)
def _production_task_names() -> frozenset[str]:
    """Read every task name from the production role.

    Returns
    -------
    frozenset[str]
        Task and handler names.
    """
    names: set[str] = set()
    for path in sorted((ADMISSION_ROLE / "tasks").glob("*.yml")):
        names.update(collect_names(yaml.safe_load(path.read_text(encoding="utf-8"))))
    handlers = ADMISSION_ROLE / "handlers/main.yml"
    names.update(collect_names(yaml.safe_load(handlers.read_text(encoding="utf-8"))))
    return frozenset(names)


def collect_names(node: object) -> cabc.Iterator[str]:
    """Yield task names from task lists and block sections.

    Parameters
    ----------
    node
        Parsed YAML value. Only list items and ``block``/``rescue``/
        ``always`` sections are treated as tasks.

    Yields
    ------
    str
        Task names in document order.
    """
    match node:
        case list():
            for item in node:
                yield from collect_names(item)
        case dict():
            name = node.get("name")
            if isinstance(name, str):
                yield name
            for key in ("block", "rescue", "always"):
                yield from collect_names(node.get(key, []))
