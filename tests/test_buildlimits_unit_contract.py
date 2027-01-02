"""The provisioned units satisfy the contract the standalone package documents.

The graceful supervisor restart in leynos/buildlimits (its ADR 001) rests on
unit directives that the package cannot enforce, because this collection
renders the units. The package pins the list in its user's guide ("Units the
restart relies on") and in `tests/cached_unit_files.py`; this module pins the
same list against the templates the admission role installs, so that a change
here that the package would reject fails in this repository instead of on a
host.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import jinja2
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
ADMISSION = REPO_ROOT / "ansible/ansible_collections/df12/buildlimits/roles/admission"
TEMPLATES = ADMISSION / "templates"

type Unit = dict[str, dict[str, list[str]]]

# Directives that would let a supervisor restart stop or restart the cache, or
# let the cache's state stop the supervisor, by dependency propagation.
BINDING_KEYS = ("PartOf", "BindsTo", "Requires", "Requisite", "BoundBy", "Upholds")


def defaults() -> dict[str, object]:
    """Load the admission role's defaults as template variables.

    Returns
    -------
    dict[str, object]
        Each default, with derived values rendered the way Ansible would.
    """
    raw = yaml.safe_load((ADMISSION / "defaults/main.yml").read_text(encoding="utf-8"))
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    rendered: dict[str, object] = {"ansible_env": {"HOME": "/home/builder"}}
    for _ in range(len(raw)):
        for key, value in raw.items():
            if isinstance(value, str):
                rendered[key] = environment.from_string(value).render(rendered).strip()
            else:
                rendered[key] = value
    return rendered


def parse_unit(text: str) -> Unit:
    """Parse unit file text into sections of ordered values.

    Parameters
    ----------
    text : str
        The unit file's contents.

    Returns
    -------
    dict[str, dict[str, list[str]]]
        Each section's directives; a repeated key keeps every value.
    """
    unit: Unit = {}
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            unit.setdefault(section, {})
            continue
        # systemd ignores whitespace on both sides of the equals sign.
        key, _, value = (part.strip() for part in line.partition("="))
        unit.setdefault(section, {}).setdefault(key, []).append(value)
    return unit


def render(name: str, **overrides: object) -> Unit:
    """Render a unit template and parse it into sections of ordered values.

    Parameters
    ----------
    name : str
        The template file name in the role's `templates` directory.
    **overrides : object
        Role variables that replace the defaults.

    Returns
    -------
    dict[str, dict[str, list[str]]]
        Each section's directives; a repeated key keeps every value.
    """
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    text = environment.from_string((TEMPLATES / name).read_text(encoding="utf-8"))
    context = {**defaults(), "ansible_managed": "managed", **overrides}
    return parse_unit(text.render(context))


def binding_keys(unit: Unit) -> list[str]:
    """List the dependency-binding directives a unit carries.

    Returns
    -------
    list[str]
        Each binding key found in any section, in sorted order.
    """
    return sorted(
        key for section in unit.values() for key in section if key in BINDING_KEYS
    )


@pytest.fixture(params=["sccache", "direct"])
def supervisor(request: pytest.FixtureRequest) -> Unit:
    """Render the supervisor unit for each cache mode."""
    return render(
        "buildlimits-supervisor.service.j2", admission_cache_mode=request.param
    )


@pytest.fixture
def cache() -> Unit:
    """Render the managed cache unit with its defaults."""
    return render("buildlimits-sccache.service.j2")


def test_the_supervisor_reports_readiness_and_waits_for_running_groups(
    supervisor: Unit,
) -> None:
    """The directives the graceful restart relies on are present and exact."""
    service = supervisor["Service"]
    assert service["Type"] == ["notify"], "restart returns when the new code is ready"
    assert service["NotifyAccess"] == ["main"], "only the supervisor may notify"
    assert service["Restart"] == ["always"], "a health failure restarts the unit"
    assert service["RestartPreventExitStatus"] == ["2"], (
        "a start-up that needs an operator stays down"
    )
    assert service["TimeoutStopSec"] == ["infinity"], (
        "systemd must never kill a supervisor that is waiting for running groups"
    )
    assert service["KillMode"] == ["mixed"], (
        "SIGTERM must reach only the main process, not a helper placing a group"
    )


def test_no_reload_verb_exists_to_bypass_the_graceful_stop(supervisor: Unit) -> None:
    """`systemctl restart` is the one command; there is no second, unsafe way."""
    assert "ExecReload" not in supervisor["Service"], "no reload hook is declared"


def test_the_cache_stays_down_while_a_recovery_barrier_exists(cache: Unit) -> None:
    """The cache honours the supervisor's restart barrier, at its documented path."""
    assert cache["Unit"]["ConditionPathExists"] == ["!%t/buildlimits/cache-recovery"], (
        "the barrier path is the one the package's recovery transaction writes"
    )


def test_restarting_the_supervisor_never_restarts_the_cache_implicitly(
    supervisor: Unit, cache: Unit
) -> None:
    """The cache is ordered after the supervisor but never bound to it."""
    assert binding_keys(cache) == [], "the cache must not be bound to the supervisor"
    assert binding_keys(supervisor) == [], "the supervisor must not be bound either"


def test_the_supervisor_only_wants_the_cache_it_orders_before() -> None:
    """With caching on, the pair is ordered and wanted but not bound."""
    unit = render("buildlimits-supervisor.service.j2", admission_cache_mode="sccache")
    assert unit["Unit"]["Wants"] == ["buildlimits-sccache.service"], (
        "the supervisor must want the cache"
    )
    assert unit["Unit"]["Before"] == ["buildlimits-sccache.service"], (
        "the supervisor must order itself before the cache"
    )
    assert render("buildlimits-sccache.service.j2")["Unit"]["After"] == [
        "buildlimits-supervisor.service"
    ], "the cache must order itself after the supervisor"


def test_direct_mode_leaves_the_cache_unmentioned() -> None:
    """Without the cache the supervisor neither wants nor orders it."""
    unit = render("buildlimits-supervisor.service.j2", admission_cache_mode="direct")
    assert "Wants" not in unit["Unit"], "direct mode must not want the cache"
    assert "Before" not in unit["Unit"], "direct mode must not order before the cache"


@pytest.mark.parametrize(
    "template",
    ["buildlimits-supervisor.service.j2", "buildlimits-sccache.service.j2"],
)
def test_documentation_points_at_the_pinned_upstream_not_a_staged_tree(
    template: str,
) -> None:
    """`Documentation=` names the package's guide at the installed revision."""
    unit = render(template)
    revision = typ.cast("str", defaults()["admission_package_rev"])
    assert unit["Unit"]["Documentation"] == [
        f"https://github.com/leynos/buildlimits/blob/{revision}/docs/users-guide.md"
    ], "the staged source tree no longer exists on the host"


def test_the_binding_check_rejects_a_bound_cache() -> None:
    """Negative control: the predicate used above flags a mutated unit."""
    mutated = render("buildlimits-sccache.service.j2")
    mutated["Unit"]["BindsTo"] = ["buildlimits-supervisor.service"]
    assert binding_keys(mutated) == ["BindsTo"], "a bound cache must be detected"
