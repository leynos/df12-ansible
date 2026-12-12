"""Default-gate contract for the production activation dispatch.

The transition suite includes the production install, unit and activation task
lists directly, because production `tasks/main.yml` also runs the host-manager
`limits.yml` preflight that the suite deliberately avoids. This contract pins
the dispatch the suite mirrors, so dropping the activation include or changing
its guard fails the default gate even though the suite does not execute
`main.yml` itself.
"""

from __future__ import annotations

from admission_package_install import ADMISSION_ROLE, role_tasks

MAIN_TASKS = ADMISSION_ROLE / "tasks/main.yml"


def _include(tasks: list[dict[str, object]], name: str) -> dict[str, object]:
    """Return the include task naming *name*."""
    return next(
        task for task in tasks if task.get("ansible.builtin.include_tasks") == name
    )


def _include_index(tasks: list[dict[str, object]], name: str) -> int:
    """Return the position of the include task naming *name*."""
    return next(
        index
        for index, task in enumerate(tasks)
        if task.get("ansible.builtin.include_tasks") == name
    )


def test_production_main_dispatches_install_units_and_activation() -> None:
    """The production dispatch still includes each task list the suite mirrors."""
    tasks = role_tasks(MAIN_TASKS)

    for name in ("install.yml", "units.yml", "activate.yml"):
        assert _include(tasks, name), f"production main must include {name}"

    activation = _include(tasks, "activate.yml")
    assert activation["when"] == "admission_activate | bool", (
        "activation must still be guarded by admission_activate"
    )

    install = _include_index(tasks, "install.yml")
    units = _include_index(tasks, "units.yml")
    activate = _include_index(tasks, "activate.yml")
    assert install < units < activate, (
        "production main must install, configure units and then activate"
    )
