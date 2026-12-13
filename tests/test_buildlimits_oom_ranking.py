"""The admission role ranks its control plane below compiles for the OOM killer.

Issue 501: the supervisor and the managed sccache server must outlive the
compiles they manage. `OOMScoreAdjust` is an exec property, so neither a slice
nor a transient scope can carry it; the role sets it on the two services only,
through drop-ins that a `daemon-reload` picks up, so that a deployment never
restarts the supervisor on its account.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from test_buildlimits_unit_contract import ADMISSION, defaults, render

TASKS = ADMISSION / "tasks"
DROP_IN = "buildlimits-control-plane-oom.conf.j2"
UNITS = (
    "buildlimits-supervisor.service.j2",
    "buildlimits-sccache.service.j2",
    "buildlimits.slice.j2",
)
# The user manager's floor for an unprivileged owner, and the compile ranking
# the package must apply to its own groups.
USER_MANAGER_FLOOR = 100


def test_the_default_sits_at_the_user_manager_floor() -> None:
    """The control plane takes the lowest score an owner may set."""
    assert (
        defaults()["admission_control_plane_oom_score_adjust"] == USER_MANAGER_FLOOR
    ), "the default is the lowest score an owner can set"


def test_the_drop_in_carries_the_configured_score() -> None:
    """The drop-in renders the role variable into the service section."""
    unit = render(DROP_IN, admission_control_plane_oom_score_adjust=150)
    assert unit == {"Service": {"OOMScoreAdjust": ["150"]}}, "only the score"


@pytest.mark.parametrize("name", UNITS)
def test_the_restart_triggering_units_do_not_carry_the_score(name: str) -> None:
    """A unit edit restarts the supervisor, so the score must live in a drop-in."""
    text = (ADMISSION / "templates" / name).read_text(encoding="utf-8")
    assert "OOMScoreAdjust" not in text, f"{name} would queue a restart"


def test_the_oom_tasks_never_notify_a_restart() -> None:
    """Applying the ranking must not queue the graceful supervisor restart."""
    tasks = yaml.safe_load((TASKS / "oom_ranking.yml").read_text(encoding="utf-8"))
    assert tasks, "the role has an OOM ranking task file"
    for task in tasks:
        assert "notify" not in task, task["name"]
    text = (TASKS / "oom_ranking.yml").read_text(encoding="utf-8")
    assert "restart_pending" not in text, "no restart marker is written"


def test_both_services_are_ranked_and_applied_live() -> None:
    """Each service gets a drop-in and has its running process re-scored."""
    text = (TASKS / "oom_ranking.yml").read_text(encoding="utf-8")
    for service in ("buildlimits-supervisor.service", "buildlimits-sccache.service"):
        assert service in text, f"{service} is ranked"
    assert "oom_score_adj" in text, "the running main process is re-scored"
    assert "daemon_reload" in text, "new starts pick the drop-in up"


def test_the_role_includes_the_ranking_after_activation() -> None:
    """The live write needs the services started, so it follows activation."""
    main = (TASKS / "main.yml").read_text(encoding="utf-8")
    assert main.index("activate.yml") < main.index("oom_ranking.yml"), "order"


def test_the_variable_is_documented_in_the_argument_specs() -> None:
    """Operators can discover the setting from the role's argument specs."""
    specs = yaml.safe_load(
        (ADMISSION / "meta/argument_specs.yml").read_text(encoding="utf-8")
    )
    options = specs["argument_specs"]["main"]["options"]
    assert options["admission_control_plane_oom_score_adjust"]["default"] == 100, (
        "the argument spec states the default"
    )


def test_template_directory_holds_the_drop_in() -> None:
    """The drop-in template exists beside the unit templates."""
    assert Path(ADMISSION / "templates" / DROP_IN).is_file(), "template exists"
