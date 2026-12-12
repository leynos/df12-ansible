"""Behavioural tests for the checked-in CodeRabbit CLI installer.

Fixtures build local release archives so the Python installer can run without
network access. Helpers execute the checked-in module with isolated
environment variables, while tests assert observable installer behaviour:
structured logs, retry normalisation, extraction failures, install-path
resolution, atomic publication, and concurrent execution.

These tests complement ``test_coderabbit_cli_role.py``. The role tests inspect
Ansible wiring and YAML structure; this module executes the installer that the
role copies and invokes, proving the role's script-level contract directly.
"""

import re
import stat
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from coderabbit_installer_log_redaction import redact_structured_logs
from coderabbit_installer_test_utils import (
    assert_installer_failure,
    run_installer,
    transient_release_server,
    write_default_release_fixture,
)
from syrupy.assertion import SnapshotAssertion

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_installer_logs_retry_attempts_timing_and_state(
    tmp_path: Path, snapshot: SnapshotAssertion
) -> None:
    """Installer must emit structured retry, timing, and stage details."""
    release_root = tmp_path / "releases"
    write_default_release_fixture(release_root)

    result = run_installer(tmp_path, release_root)

    assert result.returncode == 0, result.stdout + result.stderr
    for stage, message in (
        ("download", "attempt 1 for CodeRabbit CLI artifact"),
        ("download", "completed CodeRabbit CLI artifact download"),
        ("extract", "extracted CodeRabbit CLI archive"),
        ("install", "published CodeRabbit CLI binary and alias"),
        ("verify", "verified CodeRabbit CLI install"),
        ("install", "completed CodeRabbit CLI install"),
    ):
        assert re.search(
            rf"stage={stage} level=info duration_ms=\d+ retry_count=0 "
            rf'message="{message}"',
            result.stderr,
        ), f"missing log for stage={stage} message={message}"
    assert release_root.as_uri() not in result.stderr, "Assertion condition failed"
    assert "[SUCCESS] Installation complete\n" in result.stderr, (
        "Assertion condition failed"
    )
    assert "Installing from the NIGHTLY channel" not in result.stderr, (
        "Assertion condition failed"
    )
    assert redact_structured_logs(result.stderr) == snapshot, (
        "structured logs must match the reviewed installer output"
    )


def test_installer_reports_nightly_channel_output(tmp_path: Path) -> None:
    """Nightly channel installs must warn and print nightly completion."""
    release_root = tmp_path / "releases"
    write_default_release_fixture(release_root)

    result = run_installer(
        tmp_path,
        release_root,
        {"CODERABBIT_CHANNEL": "nightly"},
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Installing from the NIGHTLY channel" in result.stderr, (
        "Assertion condition failed"
    )
    assert "[SUCCESS] Installation complete (nightly)" in result.stderr, (
        "Assertion condition failed"
    )


def test_installer_publishes_binary_and_alias_atomically(tmp_path: Path) -> None:
    """Installer must replace binary and alias from same-directory temp paths."""
    release_root = tmp_path / "releases"
    install_dir = tmp_path / "home/.local/bin"
    old_alias_target = tmp_path / "home/.local/bin/old-coderabbit"
    write_default_release_fixture(release_root)
    install_dir.mkdir(parents=True)
    (install_dir / "coderabbit").write_text("stale binary\n", encoding="utf-8")
    old_alias_target.write_text("stale alias target\n", encoding="utf-8")
    (install_dir / "cr").symlink_to(old_alias_target)

    result = run_installer(tmp_path, release_root)
    install_path = install_dir / "coderabbit"
    alias_path = install_dir / "cr"

    assert result.returncode == 0, result.stdout + result.stderr
    assert install_path.is_file(), "Assertion condition failed"
    assert install_path.stat().st_mode & stat.S_IXUSR, "Assertion condition failed"
    assert "fake coderabbit" in install_path.read_text(encoding="utf-8"), (
        "Assertion condition failed"
    )
    assert alias_path.is_symlink(), "Assertion condition failed"
    assert alias_path.resolve() == install_path, "Assertion condition failed"
    assert alias_path.resolve() != old_alias_target, "Assertion condition failed"
    expected_fragments = (
        'message="published CodeRabbit CLI binary and alias"',
        'message="verified CodeRabbit CLI install"',
        'message="completed CodeRabbit CLI install"',
    )
    missing_fragments = tuple(
        fragment for fragment in expected_fragments if fragment not in result.stderr
    )
    assert not missing_fragments, (
        "installer success telemetry is missing publication or verification "
        f"fragments: {missing_fragments!r}"
    )


def test_installer_reports_download_failure(
    tmp_path: Path, snapshot: SnapshotAssertion
) -> None:
    """Installer must fail clearly when an archive cannot be downloaded."""
    release_root = tmp_path / "releases"
    (release_root / "latest").mkdir(parents=True)
    (release_root / "latest/VERSION").write_text("v0.0.0-test\n", encoding="utf-8")

    result = run_installer(tmp_path, release_root)

    assert_installer_failure(
        result,
        (
            "stage=download",
            "level=error",
            "retry_count=1",
            "download filesystem error",
        ),
        "download failure is missing diagnostic fragments",
    )
    assert release_root.as_uri() not in result.stderr, "Assertion condition failed"
    assert redact_structured_logs(result.stderr) == snapshot, (
        "structured logs must match the reviewed installer output"
    )


def test_installer_succeeds_after_transient_download_failure(
    tmp_path: Path, snapshot: SnapshotAssertion
) -> None:
    """Installer must retry after a transient download failure and then finish."""
    release_root = tmp_path / "releases"
    write_default_release_fixture(release_root)

    with transient_release_server(release_root) as download_url:
        result = run_installer(
            tmp_path,
            release_root,
            {
                "CODERABBIT_DOWNLOAD_RETRIES": "2",
                "CODERABBIT_DOWNLOAD_URL": download_url,
            },
        )

    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(
        r"stage=download level=warning duration_ms=\d+ retry_count=1 "
        r'message="attempt 1 failed for CodeRabbit CLI artifact"',
        result.stderr,
    ), "Assertion condition failed"
    assert re.search(
        r"stage=download level=info duration_ms=\d+ retry_count=1 "
        r'message="completed CodeRabbit CLI artifact download"',
        result.stderr,
    ), "Assertion condition failed"
    assert redact_structured_logs(result.stderr) == snapshot, (
        "structured logs must match the reviewed installer output"
    )


def test_installer_emits_non_negative_download_durations(tmp_path: Path) -> None:
    """Installer must emit non-negative download duration_ms values."""
    release_root = tmp_path / "releases"
    write_default_release_fixture(release_root)

    result = run_installer(tmp_path, release_root)

    assert result.returncode == 0, result.stdout + result.stderr
    download_lines = [
        line
        for line in result.stderr.splitlines()
        if "stage=download" in line and "level=info" in line
    ]
    assert download_lines, "No download info log line found in stderr"
    for download_line in download_lines:
        match = re.search(r"duration_ms=(\d+)", download_line)
        assert match, f"No duration_ms in download log line: {download_line!r}"
        assert int(match.group(1)) >= 0, "Assertion condition failed"


@pytest.mark.parametrize(
    ("retry_value", "expected_attempts"),
    [("invalid", 3), ("0", 1), ("-2", 1)],
)
def test_installer_normalizes_invalid_download_retries(
    tmp_path: Path, retry_value: str, expected_attempts: int
) -> None:
    """Installer must apply the documented retry budget to invalid settings."""
    release_root = tmp_path / f"releases-{retry_value}"
    install_root = tmp_path / retry_value
    (release_root / "latest").mkdir(parents=True)
    install_root.mkdir()
    (release_root / "latest/VERSION").write_text("v0.0.0-test\n", encoding="utf-8")

    result = run_installer(
        install_root,
        release_root,
        {"CODERABBIT_DOWNLOAD_RETRIES": retry_value},
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert "stage=download" in result.stderr, "failure must name the download stage"
    attempt_rows = [
        (int(match["attempt"]), int(match["retries"]))
        for match in re.finditer(
            r"stage=download level=warning duration_ms=\d+ "
            r"retry_count=(?P<retries>\d+) "
            r'message="attempt (?P<attempt>\d+) failed for CodeRabbit CLI artifact"',
            result.stderr,
        )
    ]
    assert attempt_rows == [
        (attempt, attempt) for attempt in range(1, expected_attempts + 1)
    ], "each failed download attempt must log its one-based retry count"
    assert re.search(
        r"stage=download level=error duration_ms=\d+ "
        rf"retry_count={expected_attempts - 1} "
        r'message="failed CodeRabbit CLI artifact download"',
        result.stderr,
    ), "the exhaustion record must report the retries spent before failure"


@pytest.mark.parametrize("collision_name", ["coderabbit", "cr"])
def test_installer_rejects_directory_collisions(
    tmp_path: Path, collision_name: str, snapshot: SnapshotAssertion
) -> None:
    """Installer must fail cleanly before publishing into target directories."""
    release_root = tmp_path / "releases"
    install_dir = tmp_path / 'home/quoted"line\nslash\\part/.local/bin'
    write_default_release_fixture(release_root)
    (install_dir / collision_name).mkdir(parents=True)
    stale_binary_stage = install_dir / ".coderabbit.stale"
    stale_alias_stage = install_dir / ".cr.stale"
    stale_binary_stage.write_text("stale staged binary\n", encoding="utf-8")
    stale_alias_stage.write_text("stale staged alias\n", encoding="utf-8")

    result = run_installer(
        tmp_path,
        release_root,
        {"CODERABBIT_INSTALL_DIR": str(install_dir)},
    )

    assert result.returncode != 0, "Assertion condition failed"
    assert "stage=install" in result.stderr, "Assertion condition failed"
    assert "level=error" in result.stderr, "Assertion condition failed"
    assert f"{collision_name}" in result.stderr, "Assertion condition failed"
    assert stale_binary_stage.exists(), "Assertion condition failed"
    assert stale_alias_stage.exists(), "Assertion condition failed"
    redacted_logs = redact_structured_logs(
        result.stderr,
        replacements={str(install_dir): "<install_dir>"},
    )
    assert redacted_logs == snapshot, (
        "structured logs must match the reviewed installer output"
    )


def test_installer_reports_extract_failure(
    tmp_path: Path, snapshot: SnapshotAssertion
) -> None:
    """Installer must clean temp dirs and not report success for corrupt archives."""
    release_root = tmp_path / "releases"
    temp_root = tmp_path / "tmp"
    version = "v0.0.0-test"
    latest = release_root / "latest"
    versioned = release_root / version
    temp_root.mkdir()
    latest.mkdir(parents=True)
    versioned.mkdir(parents=True)
    (latest / "VERSION").write_text(f"{version}\n", encoding="utf-8")
    (versioned / "coderabbit-linux-x64.zip").write_text(
        "not a zip archive\n", encoding="utf-8"
    )

    result = run_installer(tmp_path, release_root, {"TMPDIR": str(temp_root)})

    assert_installer_failure(
        result,
        (
            "Failed to extract CodeRabbit CLI archive",
            "stage=extract",
            "level=error",
        ),
        "archive extraction failure is missing diagnostics",
    )
    assert "extracted CodeRabbit CLI archive" not in result.stderr, (
        "Assertion condition failed"
    )
    assert not list(temp_root.glob("coderabbit-install.*")), (
        "Assertion condition failed"
    )
    assert redact_structured_logs(result.stderr) == snapshot, (
        "structured logs must match the reviewed installer output"
    )


def test_installer_reports_missing_binary_after_extract(tmp_path: Path) -> None:
    """Installer must log extract failure when a valid archive lacks the binary."""
    release_root = tmp_path / "releases"
    version = "v0.0.0-test"
    latest = release_root / "latest"
    versioned = release_root / version
    latest.mkdir(parents=True)
    versioned.mkdir(parents=True)
    (latest / "VERSION").write_text(f"{version}\n", encoding="utf-8")
    with ZipFile(versioned / "coderabbit-linux-x64.zip", "w", ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", "not the binary\n")

    result = run_installer(tmp_path, release_root)

    assert_installer_failure(
        result,
        (
            "Could not find coderabbit binary in downloaded archive",
            "stage=extract",
            "level=error",
        ),
        "missing-binary archive extraction is missing diagnostics",
    )
    assert "extracted CodeRabbit CLI archive" not in result.stderr, (
        "Assertion condition failed"
    )
