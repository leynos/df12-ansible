"""The admission role ranks its control plane for the OOM killer, on request.

`OOMScoreAdjust` is an exec property, so neither a slice nor a transient scope
can carry it; the role sets it on the two services only, through drop-ins that a
`daemon-reload` picks up, so that a deployment never restarts the supervisor on
its account. Each service has its own setting and neither is set by default: the
buildlimits package raises the processes the supervisor launches, but a
cache-miss compile is a child of the sccache server and keeps the server's
score (leynos/buildlimits#112).

The behaviour tests run the actual task file with a controlled `systemctl` and
`/proc` tree.
"""

from __future__ import annotations

import os
import sys
import typing as typ

import pytest
import yaml
from role_harness import RoleHarness, RoleHarnessConfig
from test_buildlimits_unit_contract import ADMISSION, defaults, render

if typ.TYPE_CHECKING:
    from pathlib import Path

TASKS = ADMISSION / "tasks"
DROP_IN = "buildlimits-control-plane-oom.conf.j2"
UNITS = (
    "buildlimits-supervisor.service.j2",
    "buildlimits-sccache.service.j2",
    "buildlimits.slice.j2",
)
SUPERVISOR = "buildlimits-supervisor.service"
SCCACHE = "buildlimits-sccache.service"
PIDS = {SUPERVISOR: "101", SCCACHE: "102"}
INHERITED = "200"
VARIABLES = (
    "admission_supervisor_oom_score_adjust",
    "admission_sccache_oom_score_adjust",
)
_SYSTEMCTL = """\
import os
import sys
from pathlib import Path

with Path(os.environ["OOM_TEST_TRACE"]).open("a") as trace:
    trace.write(" ".join(sys.argv[1:]) + "\\n")
if "show" in sys.argv:
    print({"buildlimits-supervisor.service": "101"}.get(sys.argv[-1], "102"))
"""


class _Host:
    """A controlled owner home, `/proc` tree and user manager."""

    def __init__(self, tmp_path: Path) -> None:
        """Lay out the fake host under `root`."""
        collections = tmp_path / "ansible_collections"
        role = collections / "fixture/admission/roles/oom"
        for name in ("tasks", "templates"):
            (role / name).mkdir(parents=True)
        (role / "tasks/main.yml").write_bytes((TASKS / "oom_ranking.yml").read_bytes())
        (role / "templates" / DROP_IN).write_bytes(
            (ADMISSION / "templates" / DROP_IN).read_bytes()
        )
        self.home = tmp_path / "home"
        self.units = self.home / ".config/systemd/user"
        self.units.mkdir(parents=True)
        self.proc = tmp_path / "proc"
        for pid in PIDS.values():
            (self.proc / pid).mkdir(parents=True)
            (self.proc / pid / "oom_score_adj").write_text(INHERITED + "\n")
        binary = tmp_path / "bin"
        binary.mkdir()
        script = binary / "systemctl"
        script.write_text(f"#!{sys.executable}\n{_SYSTEMCTL}", encoding="utf-8")
        script.chmod(0o755)
        self.trace = tmp_path / "trace"
        state = tmp_path / "state"
        state.mkdir()
        self.harness = RoleHarness(
            state,
            "fixture.admission.oom",
            config=RoleHarnessConfig(
                collections_path=collections,
                repo_root=tmp_path,
                extra_envvars={
                    "PATH": f"{binary}{os.pathsep}{os.environ['PATH']}",
                    "OOM_TEST_TRACE": str(self.trace),
                },
            ),
        )

    def variables(self, **scores: object) -> dict[str, object]:
        """Return the role variables, with no score set unless given."""
        return {
            "admission_home": str(self.home),
            "admission_proc_root": str(self.proc),
            "admission_uid": {"stdout": "1000"},
            "admission_activate": True,
            **dict.fromkeys(VARIABLES),
            **scores,
        }

    def converge(self, **scores: object) -> bool:
        """Run the task file and report whether it succeeded."""
        return self.harness.converge(self.variables(**scores)).is_successful()

    def drop_in(self, unit: str) -> Path:
        """Return the path of a unit's managed OOM drop-in."""
        return self.units / f"{unit}.d/10-oom.conf"

    def score(self, unit: str) -> str:
        """Return the running main process's score."""
        return (self.proc / PIDS[unit] / "oom_score_adj").read_text().strip()

    def calls(self) -> str:
        """Return every `systemctl` call made so far."""
        return self.trace.read_text() if self.trace.exists() else ""


@pytest.fixture
def host(tmp_path: Path) -> _Host:
    """Provide a controlled host for the ranking tasks."""
    return _Host(tmp_path)


@pytest.mark.parametrize("name", VARIABLES)
def test_neither_service_is_ranked_by_default(name: str) -> None:
    """Both settings are opt-in."""
    assert defaults()[name] is None, f"{name} must be unset by default"


def test_the_default_changes_nothing(host: _Host) -> None:
    """With no score set, the manager and processes are left alone."""
    assert host.converge(), "the unranked converge must succeed"

    assert not host.drop_in(SUPERVISOR).exists(), "no supervisor drop-in by default"
    assert not host.drop_in(SCCACHE).exists(), "no sccache drop-in by default"
    assert host.score(SUPERVISOR) == INHERITED, "the supervisor keeps its score"
    assert host.score(SCCACHE) == INHERITED, "the sccache server keeps its score"
    assert not host.calls(), "no manager call is needed"


def test_one_setting_ranks_only_its_service(host: _Host) -> None:
    """The supervisor can be ranked while the sccache server is left alone."""
    assert host.converge(admission_supervisor_oom_score_adjust=100), (
        "ranking the supervisor must succeed"
    )

    assert "OOMScoreAdjust=100" in host.drop_in(SUPERVISOR).read_text(), (
        "the drop-in carries the score"
    )
    assert host.score(SUPERVISOR) == "100", "re-scored without a restart"
    assert not host.drop_in(SCCACHE).exists(), "the unranked service gets no drop-in"
    assert host.score(SCCACHE) == INHERITED, "the sccache server keeps its score"
    assert "daemon-reload" in host.calls(), "new starts need a manager reload"
    assert "restart" not in host.calls(), "nothing may restart"


def test_unsetting_a_score_removes_only_the_role_drop_in(host: _Host) -> None:
    """Turning the setting off removes `10-oom.conf` and reloads."""
    assert host.converge(admission_sccache_oom_score_adjust=150), (
        "ranking the sccache server must succeed"
    )
    owner_drop_in = host.drop_in(SCCACHE).with_name("50-owner.conf")
    owner_drop_in.write_text("[Service]\n")
    host.trace.unlink()

    assert host.converge(), "unsetting must succeed"

    assert not host.drop_in(SCCACHE).exists(), "the role's drop-in goes"
    assert owner_drop_in.exists(), "the owner's drop-ins are not the role's"
    assert "daemon-reload" in host.calls(), "removal needs a manager reload"


@pytest.mark.parametrize("score", [800, 1000, -1, "low"])
def test_a_score_that_cannot_rank_below_compiles_is_refused(
    host: _Host, score: object
) -> None:
    """The package scores compiles at 800, so the control plane must be lower."""
    assert not host.converge(admission_supervisor_oom_score_adjust=score), (
        "the score must be refused"
    )
    assert not host.drop_in(SUPERVISOR).exists(), "a refused score writes nothing"


def test_the_drop_in_carries_only_the_score() -> None:
    """The drop-in renders one service directive."""
    unit = render(DROP_IN, item={"score": 150})
    assert unit == {"Service": {"OOMScoreAdjust": ["150"]}}, "only the score is set"


@pytest.mark.parametrize("name", UNITS)
def test_the_restart_triggering_units_do_not_carry_the_score(name: str) -> None:
    """A unit edit restarts the supervisor, so the score must live in a drop-in."""
    text = (ADMISSION / "templates" / name).read_text(encoding="utf-8")
    assert "OOMScoreAdjust" not in text, f"{name} would queue a restart"


def test_the_oom_tasks_never_notify_a_restart() -> None:
    """Applying the ranking must not queue the graceful supervisor restart."""
    text = (TASKS / "oom_ranking.yml").read_text(encoding="utf-8")
    for task in yaml.safe_load(text):
        assert "notify" not in task, task["name"]
    assert "restart_pending" not in text, "no restart marker is written"


def test_the_role_includes_the_ranking_after_activation() -> None:
    """The live write needs the services started, so it follows activation."""
    main = (TASKS / "main.yml").read_text(encoding="utf-8")
    assert main.index("activate.yml") < main.index("oom_ranking.yml"), "order"


@pytest.mark.parametrize("name", VARIABLES)
def test_the_settings_are_in_the_argument_specs(name: str) -> None:
    """Operators can discover the settings; neither declares a default."""
    specs = yaml.safe_load(
        (ADMISSION / "meta/argument_specs.yml").read_text(encoding="utf-8")
    )
    option = specs["argument_specs"]["main"]["options"][name]
    assert option["type"] == "int", "the setting is an integer"
    assert "default" not in option, "no declared default"
