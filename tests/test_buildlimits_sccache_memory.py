"""The managed sccache server's memory can be bounded, without restarting it.

The bound lives in a drop-in that a `daemon-reload` applies to a running unit; a
change to the unit file would instead queue the graceful supervisor restart.
Nothing is bounded unless a variable is set. A hard limit below the memory the
server cannot give back would have the kernel kill inside a running unit, so the
role refuses to write one.

The behaviour tests run the actual task file with a controlled `systemctl` and
control group tree.
"""

from __future__ import annotations

import os
import sys
import typing as typ

import pytest
import yaml
from role_harness import RoleHarness, RoleHarnessConfig
from test_buildlimits_unit_contract import ADMISSION, defaults

if typ.TYPE_CHECKING:
    from pathlib import Path

TASKS = ADMISSION / "tasks/sccache_memory.yml"
DROP_IN = "buildlimits-sccache-memory.conf.j2"
UNIT = "buildlimits-sccache.service"
CGROUP = "/user.slice/buildlimits.slice/" + UNIT
GIB = 1024**3
SETTINGS = {
    "admission_sccache_memory_high": "MemoryHigh",
    "admission_sccache_memory_max": "MemoryMax",
    "admission_sccache_memory_swap_max": "MemorySwapMax",
    "admission_sccache_oom_policy": "OOMPolicy",
}
_SYSTEMCTL = f"""\
import os
import sys
from pathlib import Path

with Path(os.environ["MEMORY_TEST_TRACE"]).open("a") as trace:
    trace.write(" ".join(sys.argv[1:]) + "\\n")
if "--property=NeedDaemonReload" in sys.argv:
    print(os.environ["MEMORY_TEST_STALE"])
elif os.environ["MEMORY_TEST_ACTIVE"] == "unanswered":
    sys.exit("Failed to connect to bus: Connection refused")
elif "show" in sys.argv and os.environ["MEMORY_TEST_ACTIVE"] == "yes":
    print("{CGROUP}")
"""


class _Host:
    """A controlled owner home, control group tree and user manager."""

    def __init__(
        self,
        tmp_path: Path,
        *,
        anonymous: int | None,
        shared: int = 0,
        manager: str = "current",
    ) -> None:
        """Lay out the fake host.

        `manager` is `current`, `stale` (it awaits a reload), `silent` (it does
        not answer) or `absent`.
        """
        collections = tmp_path / "ansible_collections"
        role = collections / "fixture/admission/roles/memory"
        for name in ("tasks", "templates"):
            (role / name).mkdir(parents=True)
        (role / "tasks/main.yml").write_bytes(TASKS.read_bytes())
        (role / "templates" / DROP_IN).write_bytes(
            (ADMISSION / "templates" / DROP_IN).read_bytes()
        )
        self.home = tmp_path / "home"
        units = self.home / ".config/systemd/user"
        units.mkdir(parents=True)
        self.drop_in = units / f"{UNIT}.d/20-memory.conf"
        self.cgroups = tmp_path / "cgroup"
        group = self.cgroups / CGROUP.lstrip("/")
        group.mkdir(parents=True)
        # Page cache is reclaimable, so it must not count against a new limit.
        (group / "memory.stat").write_text(
            f"anon {anonymous or 0}\nfile {500 * GIB}\nshmem {shared}\n"
        )
        self.runtime = tmp_path / "runtime"
        if manager != "absent":
            private = self.runtime / str(os.getuid()) / "systemd/private"
            private.parent.mkdir(parents=True)
            private.touch()
        active = "no" if anonymous is None else "yes"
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
            "fixture.admission.memory",
            config=RoleHarnessConfig(
                collections_path=collections,
                repo_root=tmp_path,
                extra_envvars={
                    "PATH": f"{binary}{os.pathsep}{os.environ['PATH']}",
                    "MEMORY_TEST_TRACE": str(self.trace),
                    "MEMORY_TEST_STALE": "yes" if manager == "stale" else "no",
                    "MEMORY_TEST_ACTIVE": (
                        "unanswered" if manager in {"silent", "absent"} else active
                    ),
                },
            ),
        )

    def converge(self, **settings: object) -> bool:
        """Run the task file with the given settings, all others unset."""
        result = self.harness.converge({
            "admission_home": str(self.home),
            "admission_cgroup_root": str(self.cgroups),
            "admission_runtime_root": str(self.runtime),
            "admission_activate": True,
            **dict.fromkeys(SETTINGS),
            **settings,
        })
        return result.is_successful()

    def directives(self) -> dict[str, str]:
        """Parse the drop-in's service section."""
        lines = self.drop_in.read_text().splitlines()
        return dict(line.split("=", 1) for line in lines if "=" in line)

    def calls(self) -> str:
        """Return every `systemctl` call made so far."""
        return self.trace.read_text() if self.trace.exists() else ""


@pytest.mark.parametrize("name", SETTINGS)
def test_the_server_is_unbounded_by_default(name: str) -> None:
    """Every setting is opt-in."""
    assert defaults()[name] is None, f"{name} must be unset by default"


def test_the_default_changes_nothing(tmp_path: Path) -> None:
    """With nothing set, no drop-in is written and the manager is left alone."""
    host = _Host(tmp_path, anonymous=GIB)

    assert host.converge(), "the unbounded converge must succeed"

    assert not host.drop_in.exists(), "no drop-in by default"
    assert "daemon-reload" not in host.calls(), "no reload without a change"


@pytest.mark.parametrize(("name", "directive"), SETTINGS.items())
def test_only_the_configured_directive_is_written(
    tmp_path: Path, name: str, directive: str
) -> None:
    """Each setting renders its own directive and no other."""
    host = _Host(tmp_path, anonymous=GIB)
    value = "continue" if directive == "OOMPolicy" else "48G"

    assert host.converge(**{name: value}), "the bound must be applied"

    assert host.directives() == {directive: value}, "only the configured directive"
    assert "daemon-reload" in host.calls(), "a reload applies the bound"
    assert "restart" not in host.calls(), "nothing may restart"


def test_unsetting_removes_the_drop_in_and_reloads(tmp_path: Path) -> None:
    """The bound is withdrawn without touching the owner's own drop-ins."""
    host = _Host(tmp_path, anonymous=GIB)
    assert host.converge(admission_sccache_memory_max="48G"), (
        "the bound must be applied"
    )
    owner = host.drop_in.with_name("50-owner.conf")
    owner.write_text("[Service]\n")
    host.trace.unlink()

    assert host.converge(), "withdrawing must succeed"

    assert not host.drop_in.exists(), "the role's drop-in goes"
    assert owner.exists(), "the owner's drop-ins stay"
    assert "daemon-reload" in host.calls(), "removal needs a manager reload"


def test_a_limit_below_unreclaimable_memory_is_refused(tmp_path: Path) -> None:
    """Applying it would kill inside the running server, so nothing is written."""
    host = _Host(tmp_path, anonymous=8 * GIB)

    assert not host.converge(admission_sccache_memory_max="4G"), (
        "the limit must be refused"
    )

    assert not host.drop_in.exists(), "a refused limit writes nothing"
    assert "daemon-reload" not in host.calls(), "a refused limit is not applied"


def test_a_manager_that_does_not_answer_stops_the_run(tmp_path: Path) -> None:
    """A limit that could not be checked against the server is not written."""
    host = _Host(tmp_path, anonymous=GIB, manager="silent")

    assert not host.converge(
        admission_activate=False, admission_sccache_memory_max="4G"
    ), "an unanswered query must stop the run"

    assert not host.drop_in.exists(), "an unchecked limit writes nothing"


def test_a_host_without_a_user_manager_is_bounded(tmp_path: Path) -> None:
    """No server can run without a manager, so there is nothing to protect."""
    host = _Host(tmp_path, anonymous=None, manager="absent")

    assert host.converge(admission_activate=False, admission_sccache_memory_max="4G"), (
        "a first deferred run must succeed"
    )

    assert host.directives() == {"MemoryMax": "4G"}, "the drop-in carries the limit"


def test_shared_memory_counts_against_a_new_limit(tmp_path: Path) -> None:
    """Shared memory cannot be dropped like page cache."""
    host = _Host(tmp_path, anonymous=GIB, shared=5 * GIB)

    assert not host.converge(admission_sccache_memory_max="4G"), (
        "the limit must be refused"
    )
    assert not host.drop_in.exists(), "a refused limit writes nothing"


def test_a_deferred_bound_is_reloaded_on_activation(tmp_path: Path) -> None:
    """The later run changes no file, but the manager is still out of date."""
    host = _Host(tmp_path, anonymous=GIB, manager="stale")
    assert host.converge(admission_activate=False, admission_sccache_memory_max="4G"), (
        "writing the drop-in must succeed"
    )
    assert "daemon-reload" not in host.calls(), "a deferred run does not reload"

    assert host.converge(admission_sccache_memory_max="4G"), "activation succeeds"

    assert "daemon-reload" in host.calls(), "the pending drop-in is loaded"


def test_an_unchanged_bound_is_not_reloaded_again(tmp_path: Path) -> None:
    """A second run with the manager up to date leaves it alone."""
    host = _Host(tmp_path, anonymous=GIB)
    assert host.converge(admission_sccache_memory_max="4G"), "the bound must be applied"
    host.trace.unlink()

    assert host.converge(admission_sccache_memory_max="4G"), "the run repeats"

    assert "daemon-reload" not in host.calls(), "nothing to reload"


@pytest.mark.parametrize("anonymous", [None, GIB], ids=["stopped", "small"])
def test_a_limit_the_server_fits_is_written(
    tmp_path: Path, anonymous: int | None
) -> None:
    """A stopped server, or one well inside the limit, is bounded."""
    host = _Host(tmp_path, anonymous=anonymous)

    assert host.converge(admission_sccache_memory_max="4G"), "the limit fits"

    assert host.directives() == {"MemoryMax": "4G"}, "the drop-in carries the limit"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("admission_sccache_memory_max", "4GB"),
        ("admission_sccache_memory_high", "lots"),
        ("admission_sccache_memory_swap_max", "-1"),
        ("admission_sccache_oom_policy", "kill"),
        ("admission_sccache_memory_high", "0"),
        ("admission_sccache_memory_max", "0"),
        ("admission_sccache_memory_max", "000G"),
        ("admission_sccache_memory_high", "8388608T"),
        ("admission_sccache_memory_swap_max", "999999999999999T"),
    ],
)
def test_an_unsupported_value_is_refused(tmp_path: Path, name: str, value: str) -> None:
    """Systemd ignores a malformed, zero or oversized limit, leaving no bound.

    The server is stopped, so no other check can refuse the value.
    """
    host = _Host(tmp_path, anonymous=None)

    assert not host.converge(**{name: value}), "the value must be refused"

    assert not host.drop_in.exists(), "a refused value writes nothing"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("admission_sccache_memory_swap_max", "0"),
        ("admission_sccache_memory_max", "infinity"),
        ("admission_sccache_memory_high", "8388607T"),
    ],
)
def test_a_value_at_the_edge_is_written(tmp_path: Path, name: str, value: str) -> None:
    """The refusals above must not cover values that systemd applies."""
    host = _Host(tmp_path, anonymous=None)

    assert host.converge(**{name: value}), "the value must be accepted"

    assert host.directives() == {SETTINGS[name]: value}, "written as given"


def test_the_unit_file_carries_no_bound() -> None:
    """A unit edit restarts the supervisor, so the bound stays in the drop-in."""
    text = (ADMISSION / f"templates/{UNIT}.j2").read_text(encoding="utf-8")
    for directive in SETTINGS.values():
        assert f"\n{directive}=" not in text, "bound before the first start"


def test_the_role_bounds_the_server_before_activation() -> None:
    """A first start must already carry the bound."""
    main = (ADMISSION / "tasks/main.yml").read_text(encoding="utf-8")
    assert main.index("sccache_memory.yml") < main.index("activate.yml"), (
        "no declared default"
    )


@pytest.mark.parametrize("name", SETTINGS)
def test_the_settings_are_in_the_argument_specs(name: str) -> None:
    """Operators can discover the settings; none declares a default."""
    specs = yaml.safe_load(
        (ADMISSION / "meta/argument_specs.yml").read_text(encoding="utf-8")
    )
    option = specs["argument_specs"]["main"]["options"][name]
    assert "default" not in option, "the unit file stays unchanged"
