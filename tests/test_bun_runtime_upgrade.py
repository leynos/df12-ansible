"""Exercise the complete Bun runtime install flow through an isolated role."""

import collections.abc as cabc
from contextlib import contextmanager
from hashlib import sha256
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest
import yaml
from bun_runtime_stub import BUN_GLOBAL_STUB
from role_harness import (
    FailedRoleResult,
    RoleFailureKind,
    RoleHarness,
    RoleHarnessConfig,
)

_COLLECTIONS = Path(__file__).resolve().parents[1] / "ansible/ansible_collections"
ROLE_DIR = _COLLECTIONS / "df12/workstation/roles/node_packages"
PINNED_VERSION = "1.4.2"
ROLE_NAME = "dev_env_rocky_tests.role_harness.bun_runtime"


def _bun_script(version: str, *, exit_code: int = 0) -> bytes:
    """Return a distinguishable executable for the isolated runtime tests."""
    return f"#!/bin/sh\nprintf '%s\\n' '{version}'\nexit {exit_code}\n".encode()


def _write_bun(home: Path, version: str, *, exit_code: int = 0) -> Path:
    """Write an existing Bun executable under the test-only home."""
    bun_path = home / ".bun/bin/bun"
    bun_path.parent.mkdir(parents=True, exist_ok=True)
    bun_path.write_bytes(_bun_script(version, exit_code=exit_code))
    bun_path.chmod(0o755)
    return bun_path


def _write_release_archive(archive_path: Path) -> str:
    """Write a checksummed zip with Bun's published archive structure."""
    member = ZipInfo("bun-linux-x64/bun")
    member.create_system = 3
    member.external_attr = 0o100755 << 16
    member.compress_type = ZIP_DEFLATED
    with ZipFile(archive_path, "w") as archive:
        archive.writestr(member, _bun_script(PINNED_VERSION))
    return f"sha256:{sha256(archive_path.read_bytes()).hexdigest()}"


@contextmanager
def _serve_release(archive_path: Path) -> cabc.Iterator[tuple[str, list[str]]]:
    """Serve a fixture archive locally and retain the requested paths."""
    requests: list[str] = []

    class ReleaseHandler(SimpleHTTPRequestHandler):
        """Record each request while serving only the fixture directory."""

        def do_GET(self) -> None:
            """Serve only the named archive and record each request."""
            requests.append(self.path)
            if self.path != f"/{archive_path.name}":
                self.send_error(404)
                return
            super().do_GET()

        def log_message(self, format: str, *args: object) -> None:  # ruff: ignore[builtin-argument-shadowing] - Match the base method signature.
            """Keep expected local fixture requests out of pytest output."""
            del format, args

    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        lambda *args, **kwargs: ReleaseHandler(
            *args, directory=str(archive_path.parent), **kwargs
        ),
    )
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/{archive_path.name}", requests
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def _bun_postcondition_tasks() -> list[dict[str, object]]:
    """Return Bun-only staging and check-mode assertions for the fixture."""
    return [
        {
            "name": "Inspect the Bun staging path after the full role",
            "ansible.builtin.stat": {"path": "{{ node_packages_bun_tmp.path }}"},
            "register": "bun_runtime_staging_check",
            "when": "node_packages_bun_tmp.path is defined",
        },
        {
            "name": "Assert the Bun staging path was removed",
            "ansible.builtin.assert": {
                "that": ["not bun_runtime_staging_check.stat.exists"],
            },
            "when": "node_packages_bun_tmp.path is defined",
        },
        {
            "name": "Assert check mode reports a pending Bun installation",
            "ansible.builtin.assert": {
                "that": [
                    f"bun_runtime_pending_report.msg == 'Would install bun {PINNED_VERSION}'"
                ],
            },
            "when": "ansible_check_mode and (node_packages_bun_should_install | bool)",
        },
        {
            "name": "Assert check mode does not report an unnecessary Bun installation",
            "ansible.builtin.assert": {
                "that": [
                    "bun_runtime_pending_report.skipped | default(false) | bool",
                    (
                        "'Would install bun ' not in "
                        "(bun_runtime_pending_report.msg | default(''))"
                    ),
                ],
            },
            "when": "ansible_check_mode and not (node_packages_bun_should_install | bool)",
        },
    ]


def _make_harness(tmp_path: Path) -> RoleHarness:
    """Copy the full production role and stub unrelated global package work."""
    collections = tmp_path / "ansible_collections"
    role_dir = collections / "dev_env_rocky_tests/role_harness/roles/bun_runtime"
    tasks_dir = role_dir / "tasks"
    defaults_dir = role_dir / "defaults"
    tasks_dir.mkdir(parents=True)
    defaults_dir.mkdir()
    production_tasks = yaml.safe_load((ROLE_DIR / "tasks/main.yml").read_text())
    pending_report = next(
        task
        for task in production_tasks
        if task["name"] == "Report the pending bun installation in check mode"
    )
    # Register only the copied debug result so the fixture can assert its
    # emitted message without changing the production role or runner API.
    pending_report["register"] = "bun_runtime_pending_report"
    production_tasks.extend(_bun_postcondition_tasks())
    # The role names its module in full, so point the copy at the stub below.
    copied = yaml.safe_dump(production_tasks)
    stub = "dev_env_rocky_tests.role_harness.bun_global"
    (tasks_dir / "main.yml").write_text(
        copied.replace("df12.packaging.bun_global", stub)
    )
    (defaults_dir / "main.yml").write_text((ROLE_DIR / "defaults/main.yml").read_text())
    # Keep this substitute beside the temporary role so Ansible finds it.
    modules_dir = collections / "dev_env_rocky_tests/role_harness/plugins/modules"
    modules_dir.mkdir(parents=True)
    (modules_dir / "bun_global.py").write_text(BUN_GLOBAL_STUB)
    home = tmp_path / "home"
    (home / ".bun/bin").mkdir(parents=True)
    browser = home / ".bun/bin/agent-browser"
    browser.write_text("#!/bin/sh\nexit 0\n")
    browser.chmod(0o755)
    local_bin = home / ".local/bin"
    local_bin.mkdir(parents=True)
    local_bin.chmod(0o755)  # mkdir applied the umask; match a managed host.
    (local_bin / "firecrawl-mcp").symlink_to(home / ".bun/bin/firecrawl-mcp")
    (local_bin / "tsc").symlink_to(home / ".bun/bin/tsgo")
    return RoleHarness(
        tmp_path,
        ROLE_NAME,
        config=RoleHarnessConfig(collections_path=collections, repo_root=tmp_path),
    )


def _role_vars(home: Path, url: str, checksum: str) -> dict[str, object]:
    """Return local archive overrides without changing the pinned defaults."""
    return {
        "ansible_env": {"HOME": str(home)},
        "ansible_architecture": "x86_64",
        "node_packages_bun_download_url": url,
        "node_packages_bun_checksum": checksum,
        "node_packages_download_retries": 1,
        "node_packages_install_lody": False,
    }


@pytest.mark.parametrize(
    "installed_version", [None, "1.3.14", "1.4.0", "1.4.2-canary.1"]
)
def test_missing_or_older_bun_is_replaced_and_second_run_is_unchanged(
    tmp_path: Path, installed_version: str | None
) -> None:
    """A full role run installs the verified executable and remains idempotent.

    Parameters
    ----------
    tmp_path
        Isolated Ansible workspace and managed home.
    installed_version
        Version of an existing executable, or ``None`` for a missing one.
    """
    harness = _make_harness(tmp_path)
    home = tmp_path / "home"
    bun_path = home / ".bun/bin/bun"
    before: bytes | None = None
    if installed_version is not None:
        before = _write_bun(home, installed_version).read_bytes()
    archive_path = tmp_path / "bun-linux-x64.zip"
    checksum = _write_release_archive(archive_path)
    with _serve_release(archive_path) as (url, requests):
        variables = _role_vars(home, url, checksum)
        first = harness.converge(variables)
        assert first.is_successful(), f"initial full-role install failed: {first}"
        assert bun_path.read_bytes() == _bun_script(PINNED_VERSION), (
            "full role did not install the pinned executable"
        )
        assert bun_path.read_bytes() != before, "older Bun executable was not replaced"
        assert requests == [f"/{archive_path.name}"], (
            f"expected one archive download, got {requests!r}"
        )
        second = harness.converge(variables)
        assert second.is_successful(), f"second full-role run failed: {second}"
        assert second.changed_count == 0, f"second run was not idempotent: {second}"
        assert requests == [f"/{archive_path.name}"], (
            f"second run downloaded Bun again: {requests!r}"
        )


@pytest.mark.parametrize("installed_version", ["1.4.2", "1.4.3", "2.0.0"])
def test_equal_or_newer_bun_is_preserved_without_download(
    tmp_path: Path, installed_version: str
) -> None:
    """The role keeps an equal or newer user executable byte for byte.

    Parameters
    ----------
    tmp_path
        Isolated Ansible workspace and managed home.
    installed_version
        Equal or newer version whose executable must be preserved.
    """
    harness = _make_harness(tmp_path)
    home = tmp_path / "home"
    bun_path = _write_bun(home, installed_version)
    original = bun_path.read_bytes()
    archive_path = tmp_path / "bun-linux-x64.zip"
    checksum = _write_release_archive(archive_path)
    with _serve_release(archive_path) as (url, requests):
        result = harness.converge(_role_vars(home, url, checksum))
        assert result.is_successful(), f"full-role preservation failed: {result}"
        assert bun_path.read_bytes() == original, "newer Bun executable was changed"
        assert not requests, f"preserved Bun triggered archive requests: {requests!r}"


@pytest.mark.parametrize(
    "installed_version", [None, "1.3.14", "1.4.2-canary.1", "1.4.2", "2.0.0"]
)
def test_check_mode_reports_pending_change_without_installing(
    tmp_path: Path, installed_version: str | None
) -> None:
    """Check mode probes the installed version without touching the archive.

    Parameters
    ----------
    tmp_path
        Isolated Ansible workspace and managed home.
    installed_version
        Installed version, or ``None`` for a missing executable.
    """
    harness = _make_harness(tmp_path)
    home = tmp_path / "home"
    bun_path = home / ".bun/bin/bun"
    original: bytes | None = None
    if installed_version is not None:
        original = _write_bun(home, installed_version).read_bytes()
    archive_path = tmp_path / "bun-linux-x64.zip"
    checksum = _write_release_archive(archive_path)
    with _serve_release(archive_path) as (url, requests):
        result = harness.check(_role_vars(home, url, checksum))
        assert result.is_successful(), f"full-role check mode failed: {result}"
        assert result.changed_count == int(
            installed_version in {None, "1.3.14", "1.4.2-canary.1"}
        ), f"check mode reported the wrong pending change: {result}"
        assert not requests, f"check mode requested the archive: {requests!r}"
        assert (bun_path.read_bytes() if bun_path.exists() else None) == original, (
            "check mode changed the Bun executable"
        )


@pytest.mark.parametrize(("version", "exit_code"), [("1.3.14", 42), ("unusable", 0)])
def test_failed_version_probe_preserves_existing_bun(
    tmp_path: Path, version: str, exit_code: int
) -> None:
    """An unusable existing executable fails before downloading a release.

    Parameters
    ----------
    tmp_path
        Isolated Ansible workspace and managed home.
    version
        Version output from the existing executable, valid or malformed.
    exit_code
        Exit status of its version probe.
    """
    harness = _make_harness(tmp_path)
    home = tmp_path / "home"
    bun_path = _write_bun(home, version, exit_code=exit_code)
    original = bun_path.read_bytes()
    archive_path = tmp_path / "bun-linux-x64.zip"
    checksum = _write_release_archive(archive_path)
    with _serve_release(archive_path) as (url, requests):
        result = harness.converge(_role_vars(home, url, checksum))
        assert isinstance(result, FailedRoleResult), (
            f"unusable version probe did not fail the role: {result}"
        )
        assert result.failed_count > 0, (
            f"version probe did not produce a completed task failure: {result}"
        )
        assert any(
            reason.kind is RoleFailureKind.TASK_FAILURES
            for reason in result.failure_reasons
        ), f"version probe failed outside the task execution path: {result}"
        assert bun_path.read_bytes() == original, "failed probe replaced Bun"
        assert not requests, f"failed probe requested the archive: {requests!r}"


def test_checksum_mismatch_preserves_existing_bun(tmp_path: Path) -> None:
    """A bad archive digest fails before the installed binary is replaced.

    Parameters
    ----------
    tmp_path
        Isolated Ansible workspace and managed home.
    """
    harness = _make_harness(tmp_path)
    home = tmp_path / "home"
    bun_path = _write_bun(home, "1.3.14")
    original = bun_path.read_bytes()
    archive_path = tmp_path / "bun-linux-x64.zip"
    _write_release_archive(archive_path)
    with _serve_release(archive_path) as (url, requests):
        result = harness.converge(_role_vars(home, url, f"sha256:{'0' * 64}"))
        assert isinstance(result, FailedRoleResult), (
            f"checksum mismatch did not fail the role: {result}"
        )
        assert result.failed_count > 0, (
            f"checksum mismatch did not produce a completed task failure: {result}"
        )
        assert any(
            reason.kind is RoleFailureKind.TASK_FAILURES
            for reason in result.failure_reasons
        ), f"checksum mismatch failed outside the task execution path: {result}"
        assert bun_path.read_bytes() == original, "bad archive replaced Bun"
        assert requests == [f"/{archive_path.name}"] * 2, (
            f"expected the initial download and one retry, got {requests!r}"
        )


def test_decision_diagnostic_is_bounded_and_visible_at_verbosity_one() -> None:
    """The version decision exposes bounded state without raw probe output."""
    tasks = yaml.safe_load((ROLE_DIR / "tasks/main.yml").read_text())
    named = {task["name"]: task for task in tasks}
    diagnostic = named["Report bun runtime installation decision"][
        "ansible.builtin.debug"
    ]
    assert diagnostic["verbosity"] == 1, "decision is not visible at verbosity 1"
    assert set(diagnostic["msg"]) == {
        "operation",
        "installed_state",
        "target_version",
        "will_install",
        "check_mode",
    }, "decision fields are unbounded or incomplete"
    state_expression = diagnostic["msg"]["installed_state"]
    assert all(
        f"'{state}'" in state_expression
        for state in ("absent", "older", "equal", "newer")
    ), "installed state does not distinguish all bounded outcomes"
    assert " if " in state_expression and " else" in state_expression, (
        "installed state must be selected by conditional checks"
    )
    assert "node_packages_bun_installed_version.stdout" in state_expression, (
        "installed state does not inspect the version probe"
    )
    assert all(
        "stdout" not in str(value)
        for key, value in diagnostic["msg"].items()
        if key != "installed_state"
    ), "diagnostic emits unbounded version probe output"
