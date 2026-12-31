"""The role tasks that install and remove the Lody OOM-score tiers.

They run against a controlled owner home and `systemctl`.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
import yaml
from role_harness import RoleHarness, RoleHarnessConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
HELPER = ROLE / "files/lody_oom_tiers.py"
_SYSTEMCTL = """\
import os
import sys
from pathlib import Path

words = [a for a in sys.argv[1:] if not a.startswith("-")]
with Path(os.environ["TIER_TEST_TRACE"]).open("a") as trace:
    trace.write(" ".join(words) + "\\n")
if words[0] == "show":
    print("Id=" + words[-1])
    print("LoadState=loaded")
    print("ActiveState=inactive")
    print("UnitFileState=disabled")
    print("MainPID=0")
    print("OOMScoreAdjust=" + os.environ["TIER_TEST_SCORE"])
elif words[0] == "is-enabled":
    print("disabled")
    sys.exit(1)
"""
DROP_IN = ".config/systemd/user/lody-daemon.service.d/zz-agent-tools-oom.conf"
SERVICE = ".config/systemd/user/lody-oom-tiers.service"
INSTALLED = ".local/libexec/lody-oom-tiers"


class _Host:
    """A controlled owner home and user manager for the role tasks."""

    def __init__(self, tmp_path: Path, *, score: str = "100") -> None:
        """Lay out the fake host under `root`."""
        collections = tmp_path / "ansible_collections"
        role = collections / "fixture/lody/roles/tiers"
        for name in ("tasks", "files"):
            (role / name).mkdir(parents=True)
        (role / "tasks/main.yml").write_bytes(
            (ROLE / "tasks/lody_oom_tiers.yml").read_bytes()
        )
        (role / "files/lody_oom_tiers.py").write_bytes(HELPER.read_bytes())
        self.home = tmp_path / "home"
        self.home.mkdir()
        state = tmp_path / "state"
        state.mkdir()
        binary = tmp_path / "bin"
        binary.mkdir()
        systemctl = binary / "systemctl"
        systemctl.write_text(f"#!{sys.executable}\n{_SYSTEMCTL}", encoding="utf-8")
        systemctl.chmod(0o755)
        self.trace = tmp_path / "trace"
        self.harness = RoleHarness(
            state,
            "fixture.lody.tiers",
            config=RoleHarnessConfig(
                collections_path=collections,
                repo_root=tmp_path,
                extra_envvars={
                    "PATH": f"{binary}{os.pathsep}{os.environ['PATH']}",
                    "TIER_TEST_TRACE": str(self.trace),
                    "TIER_TEST_SCORE": score,
                },
            ),
        )

    def converge(self, **settings: object) -> bool:
        """Run the tasks against the controlled user manager."""
        return self.harness.converge(self.variables(**settings)).is_successful()

    def calls(self) -> list[str]:
        """Return the `systemctl` calls made since the trace was cleared."""
        return self.trace.read_text().splitlines() if self.trace.exists() else []

    def check(self, **settings: object) -> bool:
        """Run the tasks in check mode, which touches no user manager."""
        return self.harness.check(self.variables(**settings)).is_successful()

    def variables(self, **settings: object) -> dict[str, object]:
        """Return the role variables."""
        return {
            "ansible_env": {"HOME": str(self.home)},
            "agent_tools_enable_lody": True,
            "agent_tools_systemd_user_environment": {},
            "agent_tools_lody_oom_tiers_enabled": True,
            "agent_tools_lody_oom_score_lody": 100,
            "agent_tools_lody_oom_score_agent": 300,
            "agent_tools_lody_oom_score_work": 800,
            "agent_tools_lody_oom_tier_interval": 2,
            "agent_tools_lody_oom_agent_binaries": "~/.lody/agent-binaries",
            **settings,
        }


@pytest.mark.parametrize(
    "settings",
    [
        {"agent_tools_lody_oom_score_agent": 900},
        {"agent_tools_lody_oom_score_work": 1001},
        {"agent_tools_lody_oom_score_lody": -1},
        {"agent_tools_lody_oom_tier_interval": 0},
        {"agent_tools_lody_oom_agent_binaries": "agents"},
        {"agent_tools_lody_oom_agent_binaries": "/opt/a dir"},
    ],
    ids=[
        "agent-above-work",
        "work-too-high",
        "negative",
        "no-interval",
        "relative",
        "space",
    ],
)
def test_an_unsupported_setting_is_refused(
    tmp_path: Path, settings: dict[str, object]
) -> None:
    """Out-of-order tiers would invert the ranking."""
    assert not _Host(tmp_path).check(**settings), (
        "an unsupported setting must be refused"
    )


def test_converge_installs_the_tiers_without_touching_lody(tmp_path: Path) -> None:
    """The drop-in, helper and service arrive by reload alone."""
    host = _Host(tmp_path)

    assert host.converge(), "the tiers must install"

    assert "OOMScoreAdjust=100" in (host.home / DROP_IN).read_text().splitlines(), (
        "the drop-in sets the Lody score"
    )
    assert (host.home / INSTALLED).read_bytes() == HELPER.read_bytes(), (
        "the shipped helper is installed"
    )
    unit = (host.home / SERVICE).read_text()
    assert "--agent-score 300" in unit and "--work-score 800" in unit, (
        "the unit passes the tier scores"
    )
    assert "--agent-binaries ~/.lody/agent-binaries" in unit, "the directory"
    assert "--once" not in unit and "--adopt-lody" not in unit, (
        "the long-running service only raises"
    )
    calls = host.calls()
    wanted = {
        "daemon-reload",
        "start lody-oom-tiers.service",
        "enable lody-oom-tiers.service",
    }
    assert wanted <= set(calls), "a reload, then the helper started and enabled"
    lody = [call for call in calls if call.endswith("lody-daemon.service")]
    assert all(call.startswith("show ") for call in lody), lody


def test_configured_scores_reach_the_drop_in_and_service(tmp_path: Path) -> None:
    """An owner's own tiers are rendered, not the defaults."""
    host = _Host(tmp_path, score="150")

    assert host.converge(
        agent_tools_lody_oom_score_lody=150,
        agent_tools_lody_oom_score_agent=350,
        agent_tools_lody_oom_score_work=850,
        agent_tools_lody_oom_tier_interval=7,
        agent_tools_lody_oom_agent_binaries="/opt/agents",
    ), "the tiers must install"

    drop_in = (host.home / DROP_IN).read_text().splitlines()
    assert "OOMScoreAdjust=150" in drop_in, "the configured Lody score"
    words = (host.home / SERVICE).read_text().split()
    for flag, value in (
        ("--lody-score", "150"),
        ("--agent-score", "350"),
        ("--work-score", "850"),
        ("--interval", "7"),
        ("--agent-binaries", "/opt/agents"),
    ):
        assert words[words.index(flag) + 1] == value, flag


def test_a_conflicting_score_assignment_fails_the_run(tmp_path: Path) -> None:
    """A later drop-in that wins must not pass as success."""
    host = _Host(tmp_path, score="200")

    assert not host.converge(), "the effective score differs from the configured one"


def test_disabling_removes_what_the_role_installed(tmp_path: Path) -> None:
    """The owner's own drop-ins stay."""
    host = _Host(tmp_path)
    assert host.converge(), "the tiers must install"
    owner = (host.home / DROP_IN).with_name("override.conf")
    owner.write_text("[Service]\n")
    host.trace.unlink()

    assert host.converge(agent_tools_lody_oom_tiers_enabled=False), (
        "removal must succeed"
    )

    for path in (DROP_IN, SERVICE, INSTALLED):
        assert not (host.home / path).exists(), path
    assert owner.exists(), "the owner's drop-ins stay"
    assert "daemon-reload" in host.calls(), "removal needs a reload"


def test_disabled_tiers_leave_an_untouched_host_alone(tmp_path: Path) -> None:
    """By default the role does not call the user manager at all."""
    host = _Host(tmp_path)

    assert host.converge(agent_tools_lody_oom_tiers_enabled=False), (
        "a disabled run must succeed"
    )

    assert not host.calls(), "no manager call by default"


def test_the_tiers_are_off_by_default() -> None:
    """The role changes nothing until the owner opts in."""
    defaults = (ROLE / "defaults/main.yml").read_text(encoding="utf-8")
    assert "\nagent_tools_lody_oom_tiers_enabled: false\n" in defaults, "off by default"


def test_nothing_in_the_tier_tasks_restarts_lody() -> None:
    """A restart would cut off every running agent turn."""
    text = (ROLE / "tasks/lody_oom_tiers.yml").read_text(encoding="utf-8")
    for block in text.split("- name:"):
        if "state: restarted" in block:
            assert "name: lody-oom-tiers.service" in block, "only the helper restarts"


def test_the_role_entry_point_imports_the_tiers_after_the_daemon() -> None:
    """An ordinary converge of the role reaches the tier tasks."""
    main = yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))
    imports = [task.get("ansible.builtin.import_tasks") for task in main]

    assert imports.index("lody_daemon.yml") < imports.index("lody_oom_tiers.yml"), (
        "the tiers follow the daemon they rank"
    )
