"""Exercise the system role's PSI kernel argument handling through Ansible.

The role normally edits ``/etc`` and runs grubby. This suite copies the PSI
task files, defaults, variables and argument specification verbatim into a
disposable collection role and points the internal path variables at a
temporary tree. The Molecule scenario's fake ``grubby`` script stands in for
the real tool and records every call, so the tests can assert both the final
files and the exact grubby arguments.

What this proves is what a container cannot: grubby is called once with the
literal argument, a second converge changes nothing, check mode writes nothing,
and a pending reboot is reported and cleared. Whether a real boot enables PSI
is an operator check described in ``docs/users-guide.md``.

Run with::

    make test
"""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import pytest
import yaml
from role_harness import RoleHarness, RoleHarnessConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
FAKE_GRUBBY = ROLE_DIR / "molecule/rocky10/files/fake-grubby.sh"
FIXTURE_FILES = (
    "tasks/psi.yml",
    "tasks/psi_boot.yml",
    "tasks/psi_token_file.yml",
    "defaults/main.yml",
    "vars/main.yml",
    "meta/argument_specs.yml",
)
GRUB_DEFAULTS = 'GRUB_TIMEOUT=5\nGRUB_CMDLINE_LINUX="crashkernel=auto rhgb quiet"\n'
STALE_ENTRIES = "ro rhgb quiet\nro rhgb quiet\n"
RUNNING_WITHOUT_PSI = "BOOT_IMAGE=/vmlinuz ro rhgb quiet\n"
RUNNING_WITH_PSI = "BOOT_IMAGE=/vmlinuz ro rhgb quiet psi=1\n"


@dataclasses.dataclass(frozen=True, slots=True)
class Host:
    """The temporary files and harness that stand in for one managed host."""

    harness: RoleHarness
    root: Path

    @property
    def variables(self) -> dict[str, object]:
        """Internal path overrides that redirect the role."""
        return {
            "system_psi_grubby": str(self.root / "bin/fake-grubby.sh"),
            "system_psi_running_cmdline_file": str(self.root / "proc-cmdline"),
            "system_psi_kernel_cmdline_file": str(self.root / "kernel-cmdline"),
            "system_psi_grub_defaults_file": str(self.root / "grub-defaults"),
            "system_psi_reboot_marker": str(self.root / "reboot-marker"),
        }

    def with_enabled(self, *, is_enabled: bool) -> dict[str, object]:
        """Return the path overrides plus the switch."""
        return {**self.variables, "system_psi_enabled": is_enabled}

    @property
    def entries(self) -> list[str]:
        """Argument lines of the fake boot entries."""
        return (self.root / "bin/fake-grubby.entries").read_text().splitlines()

    @property
    def updates(self) -> list[str]:
        """Grubby calls that modified boot entries."""
        log = self.root / "bin/fake-grubby.log"
        lines = log.read_text().splitlines() if log.exists() else []
        return [line for line in lines if line.startswith("--update-kernel")]

    @property
    def marker(self) -> Path:
        """Path of the reboot-pending marker."""
        return self.root / "reboot-marker"

    def read(self, name: str) -> str:
        """Return the content of one fixture file."""
        return (self.root / name).read_text()


def _build_role(collections: Path) -> None:
    """Copy the production PSI files into a disposable collection role."""
    role = collections / "dev_env_rocky_tests/role_harness/roles/psi_fixture"
    for name in FIXTURE_FILES:
        destination = role / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROLE_DIR / name, destination)
    (role / "tasks/main.yml").write_text(
        yaml.safe_dump([{"ansible.builtin.include_tasks": "psi.yml"}]),
        encoding="utf-8",
    )


@dataclasses.dataclass(frozen=True, slots=True)
class HostState:
    """Initial content of the files a host exposes; ``None`` means absent."""

    entries: str = STALE_ENTRIES
    running: str = RUNNING_WITHOUT_PSI
    kernel_cmdline: str | None = "ro rhgb quiet\n"
    grub: str | None = GRUB_DEFAULTS


def _make_host(tmp_path: Path, state: HostState | None = None) -> Host:
    """Create the fixture host: fake grubby, boot sources and a harness."""
    state = state or HostState()
    collections = tmp_path / "ansible_collections"
    _build_role(collections)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shutil.copy(FAKE_GRUBBY, bin_dir / "fake-grubby.sh")
    (bin_dir / "fake-grubby.entries").write_text(state.entries, encoding="utf-8")
    (tmp_path / "proc-cmdline").write_text(state.running, encoding="utf-8")
    for name, content in (
        ("kernel-cmdline", state.kernel_cmdline),
        ("grub-defaults", state.grub),
    ):
        if content is not None:
            (tmp_path / name).write_text(content, encoding="utf-8")
    harness = RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.psi_fixture",
        config=RoleHarnessConfig(collections_path=collections, repo_root=tmp_path),
    )
    return Host(harness=harness, root=tmp_path)


def test_enabling_updates_every_source_once_and_flags_a_reboot(tmp_path: Path) -> None:
    """A stale host gains ``psi=1`` everywhere and is told to reboot."""
    host = _make_host(tmp_path)

    result = host.harness.converge(host.with_enabled(is_enabled=True))

    assert result.is_successful(), result
    assert host.updates == ["--update-kernel=ALL --args=psi=1"], (
        "grubby must run once with the literal argument"
    )
    assert all("psi=1" in line.split() for line in host.entries), (
        "every boot entry must gain psi=1"
    )
    assert host.read("kernel-cmdline") == "ro rhgb quiet psi=1\n", (
        "the kernel-install command line must gain psi=1"
    )
    assert 'GRUB_CMDLINE_LINUX="crashkernel=auto rhgb quiet psi=1"' in host.read(
        "grub-defaults"
    ), "the GRUB assignment must gain psi=1"
    assert "GRUB_TIMEOUT=5" in host.read("grub-defaults"), "other lines must survive"
    assert host.marker.exists(), "the pending reboot must be recorded"


def test_a_second_converge_changes_nothing(tmp_path: Path) -> None:
    """Re-running after the argument is in place makes no change and no call."""
    host = _make_host(tmp_path)
    variables = host.with_enabled(is_enabled=True)

    host.harness.idempotence(variables)

    assert len(host.updates) == 1, "grubby must run only for the first converge"


def test_check_mode_reports_without_writing(tmp_path: Path) -> None:
    """Check mode sees the stale entries, reports a change and writes nothing."""
    host = _make_host(tmp_path)

    result = host.harness.check(host.with_enabled(is_enabled=True))

    assert result.is_successful(), result
    assert result.changed_count > 0, "check mode must report the pending change"
    assert host.updates == [], "grubby must not modify entries in check mode"
    assert host.entries == STALE_ENTRIES.splitlines(), "entries must be untouched"
    assert host.read("kernel-cmdline") == "ro rhgb quiet\n", (
        "the kernel-install command line must lose psi=1"
    )
    assert host.read("grub-defaults") == GRUB_DEFAULTS, (
        "the grub defaults must lose psi=1"
    )
    assert not host.marker.exists(), "check mode must not write the marker"


def test_a_rebooted_host_needs_no_marker(tmp_path: Path) -> None:
    """Once the running kernel has the argument, a stale marker is removed."""
    host = _make_host(
        tmp_path,
        HostState(
            entries="ro rhgb quiet psi=1\n",
            running=RUNNING_WITH_PSI,
            kernel_cmdline="ro rhgb quiet psi=1\n",
            grub=GRUB_DEFAULTS.replace("quiet", "quiet psi=1"),
        ),
    )
    host.marker.write_text("stale\n", encoding="utf-8")

    result = host.harness.converge(host.with_enabled(is_enabled=True))

    assert result.is_successful(), result
    assert host.updates == [], "grubby must not modify entries"
    assert not host.marker.exists(), "a satisfied host must have no marker"


def test_disabling_removes_only_the_psi_argument(tmp_path: Path) -> None:
    """Switching off strips ``psi=1`` everywhere and flags a reboot."""
    host = _make_host(
        tmp_path,
        HostState(
            entries="ro rhgb psi=1 quiet\n",
            running=RUNNING_WITH_PSI,
            kernel_cmdline="ro rhgb psi=1 quiet\n",
            grub=GRUB_DEFAULTS.replace("rhgb quiet", "rhgb psi=1 quiet"),
        ),
    )
    variables = host.with_enabled(is_enabled=False)

    host.harness.idempotence(variables)

    assert host.updates == ["--update-kernel=ALL --remove-args=psi=1"], (
        "grubby must remove only psi=1"
    )
    assert host.entries == ["ro rhgb quiet"], (
        "entries must lose psi=1 and keep other arguments"
    )
    assert host.read("kernel-cmdline") == "ro rhgb quiet\n", (
        "the kernel-install command line must lose psi=1"
    )
    assert host.read("grub-defaults") == GRUB_DEFAULTS, (
        "the grub defaults must lose psi=1"
    )
    assert host.marker.exists(), "the running kernel still has psi=1"


def test_enabling_replaces_a_contradicting_psi_zero(tmp_path: Path) -> None:
    """``psi=0`` in a boot source is replaced, not duplicated."""
    host = _make_host(tmp_path, HostState(kernel_cmdline="ro psi=0 quiet\n"))

    result = host.harness.converge(host.with_enabled(is_enabled=True))

    assert result.is_successful(), result
    assert host.read("kernel-cmdline") == "ro quiet psi=1\n", (
        "psi=0 must be replaced, not duplicated"
    )


def test_absent_sources_are_not_created(tmp_path: Path) -> None:
    """Missing kernel-install and grub defaults files stay missing."""
    host = _make_host(tmp_path, HostState(kernel_cmdline=None, grub=None))

    result = host.harness.converge(host.with_enabled(is_enabled=True))

    assert result.is_successful(), result
    assert not (tmp_path / "kernel-cmdline").exists(), (
        "an absent kernel-install file must stay absent"
    )
    assert not (tmp_path / "grub-defaults").exists(), (
        "an absent grub defaults file must stay absent"
    )


def test_an_unparsable_grub_assignment_is_left_alone(tmp_path: Path) -> None:
    """A GRUB_CMDLINE_LINUX the role cannot parse is never rewritten."""
    grub = "GRUB_CMDLINE_LINUX='ro quiet'\n"
    host = _make_host(tmp_path, HostState(grub=grub))

    result = host.harness.converge(host.with_enabled(is_enabled=True))

    assert result.is_successful(), result
    assert host.read("grub-defaults") == grub, (
        "an unparsable assignment must be left byte for byte"
    )


@pytest.mark.parametrize("is_enabled", [True, False])
def test_a_host_without_boot_entries_is_not_updated(
    tmp_path: Path, *, is_enabled: bool
) -> None:
    """No boot entries means no grubby update, and the run still succeeds."""
    host = _make_host(tmp_path, HostState(entries="", running=RUNNING_WITH_PSI))

    result = host.harness.converge(host.with_enabled(is_enabled=is_enabled))

    assert result.is_successful(), result
    assert host.updates == [], "grubby must not modify entries"


@pytest.mark.parametrize("is_enabled", [True, False])
def test_a_host_without_grubby_skips_the_whole_step(
    tmp_path: Path, *, is_enabled: bool
) -> None:
    """Without grubby the run succeeds and leaves every boot source untouched."""
    state = HostState(entries="", running=RUNNING_WITHOUT_PSI)
    host = _make_host(tmp_path, state)
    variables = {
        **host.with_enabled(is_enabled=is_enabled),
        "system_psi_grubby": str(tmp_path / "bin/absent-grubby"),
    }

    host.harness.idempotence(variables)

    assert host.updates == [], "grubby must not be called"
    assert host.read("kernel-cmdline") == "ro rhgb quiet\n", (
        "the kernel-install command line must be left alone"
    )
    assert host.read("grub-defaults") == GRUB_DEFAULTS, (
        "the grub defaults must be left alone"
    )
    assert not host.marker.exists(), "no reboot may be announced for a skipped step"


@pytest.mark.parametrize(
    ("code", "is_skipped"),
    [(1, True), (127, True), (2, False)],
    ids=("bash-missing", "dash-missing", "other-failure"),
)
def test_only_a_missing_command_status_skips_the_grubby_lookup(
    tmp_path: Path, code: int, *, is_skipped: bool
) -> None:
    """Bash reports a missing command as 1 and dash as 127; any other fails."""
    host = _make_host(tmp_path)
    shell = tmp_path / "bin/fake-shell"
    shell.write_text(f"#!/bin/sh\nexit {code}\n", encoding="utf-8")
    shell.chmod(0o755)
    tasks = next(tmp_path.glob("ansible_collections/**/tasks/psi.yml"))
    source = tasks.read_text(encoding="utf-8")
    assert source.count("- /bin/sh\n") == 1, "the lookup must run one shell"
    tasks.write_text(source.replace("- /bin/sh\n", f"- {shell}\n"), encoding="utf-8")

    result = host.harness.converge(host.with_enabled(is_enabled=True))

    assert result.is_successful() is is_skipped, (
        f"exit {code} must {'skip the step' if is_skipped else 'fail the run'}"
    )
    assert host.updates == [], "grubby must not be called"
