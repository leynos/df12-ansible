"""Properties of querying and applying a unit's kernel memory limits.

`user_unit.query` and `apply` are run against `FakeManager` for generated limits
and kernel figures: one apply must leave the kernel holding them with no runtime
drop-in, and a second must only read.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from ansible_collections.df12.buildlimits.plugins.module_utils import user_unit
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.user_unit_fake import (
    FILES,
    PROPERTIES,
    UNIT,
    FakeManager,
)
from hypothesis import given
from hypothesis import strategies as st

PAGE = 4096
# At least a page, so that an idle unit fits.
LIMITS = st.just("infinity") | st.integers(PAGE, 2**63 - 1).map(str)
HELD = st.just("max") | st.integers(0, 2**40).map(lambda n: str(n * PAGE))


def _run(fake: FakeManager) -> tuple[bool, dict[str, str]]:
    """Query and apply once, reporting whether the plan had anything to write."""
    unit = user_unit.UserUnit(
        name=UNIT,
        runtime_dir=fake.runtime,
        cgroup_root=fake.cgroups,
        run_command=fake,
    )
    plan = user_unit.query(unit, page_size=PAGE, expected={})
    after = user_unit.apply(unit, plan, page_size=PAGE, expected={})
    return bool(plan.changes), dict(after.kernel)


@given(st.tuples(LIMITS, LIMITS, LIMITS), st.tuples(HELD, HELD, HELD))
def test_a_second_apply_changes_nothing(
    limits: tuple[str, str, str], held: tuple[str, str, str]
) -> None:
    """One apply converges the kernel and leaves no runtime drop-in."""
    with tempfile.TemporaryDirectory() as root:
        fake = FakeManager(Path(root), limits)
        (fake.group / "memory.stat").write_text("anon 0\nshmem 0\n")
        for name, value in zip(FILES, held, strict=True):
            (fake.group / name).write_text(value + "\n")

        _, first = _run(fake)
        fake.calls.clear()
        changed, second = _run(fake)

        assert not changed, (limits, held, first)
        assert second == first, "the kernel is unchanged"
        assert fake.verbs() == ["show"], "only read"
        assert not list(fake.control.glob("50-*.conf")), "no drop-in stays"
        assert list(first) == list(PROPERTIES), "every limit is reported"
