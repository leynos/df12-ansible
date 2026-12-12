"""Telemetry tests for the checked-in CodeRabbit CLI installer."""

import re
import subprocess
from pathlib import Path

import pytest
from coderabbit_installer_test_utils import (
    InstallOutcome,
    OccupiedInstallOutcome,
    load_installer_module,
    loaded_installer_sibling,
    run_installer,
    transient_release_server,
    write_default_release_fixture,
)


def _telemetry_lines(stderr: str) -> list[str]:
    """Return installer telemetry lines from stderr."""
    return [
        line for line in stderr.splitlines() if line.startswith("telemetry=installer ")
    ]


def _trace_lines(stderr: str) -> list[str]:
    """Return installer trace span lines from stderr."""
    return [line for line in stderr.splitlines() if line.startswith("trace=installer ")]


def _run_retrying_download_install(tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """Run the installer against a transient server that fails once."""
    release_root = tmp_path / "releases"
    write_default_release_fixture(release_root)

    with transient_release_server(release_root) as download_url:
        return run_installer(
            tmp_path,
            release_root,
            {
                "CODERABBIT_DOWNLOAD_RETRIES": "2",
                "CODERABBIT_DOWNLOAD_URL": download_url,
            },
        )


def _assert_failure_telemetry_without_paths(
    stderr: str,
    *,
    required_outcomes: tuple[tuple[str, str], ...],
    forbidden_values: tuple[str, ...],
    forbidden_outcomes: tuple[tuple[str, str], ...] = (),
) -> None:
    """Assert failure telemetry stays bounded and omits path-like values."""
    telemetry = _telemetry_lines(stderr)

    for stage, outcome in required_outcomes:
        assert any(f"stage={stage} outcome={outcome}" in line for line in telemetry), (
            f"missing telemetry for stage={stage} outcome={outcome}"
        )

    for stage, outcome in forbidden_outcomes:
        assert all(
            f"stage={stage} outcome={outcome}" not in line for line in telemetry
        ), f"unexpected telemetry for stage={stage} outcome={outcome}"

    for value in forbidden_values:
        assert all(value not in line for line in telemetry), (
            f"telemetry must not include sensitive value {value!r}"
        )


@pytest.fixture
def successful_install(tmp_path: Path) -> InstallOutcome:
    """Run the installer against the shared successful release fixture."""
    release_root = tmp_path / "releases"
    write_default_release_fixture(release_root)
    return InstallOutcome(run_installer(tmp_path, release_root), release_root)


@pytest.fixture
def stale_release_install(tmp_path: Path) -> InstallOutcome:
    """Run the installer against a release tree missing its archives."""
    release_root = tmp_path / "releases"
    (release_root / "latest").mkdir(parents=True)
    (release_root / "latest/VERSION").write_text("v0.0.0-test\n", encoding="utf-8")
    return InstallOutcome(run_installer(tmp_path, release_root), release_root)


@pytest.fixture
def occupied_install(tmp_path: Path) -> OccupiedInstallOutcome:
    """Run the installer with the target install directory already occupied."""
    release_root = tmp_path / "releases"
    install_dir = tmp_path / "home/.local/bin"
    write_default_release_fixture(release_root)
    (install_dir / "coderabbit").mkdir(parents=True)
    return OccupiedInstallOutcome(
        run_installer(tmp_path, release_root), release_root, install_dir
    )


class TestOperationCloseLogging:
    """Exercise the shared operation-close event sequence."""

    def test_log_and_close_emits_ordered_records_with_shared_metrics(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The log and paired close events must share one metric snapshot."""
        load_installer_module()
        logging_module = loaded_installer_sibling("coderabbit_install_logging")
        expected_metrics = logging_module.LogMetrics(duration_ms=17, retry_count=2)
        observed_events: list[tuple[str, str, str, str, object]] = []
        metrics_calls = 0

        def fixed_elapsed_metrics(started_at: float, *, retry_count: int = 0) -> object:
            """Return the same deterministic metrics for the close boundary."""
            nonlocal metrics_calls
            assert started_at == pytest.approx(4.5), (
                "the close event should reuse the operation start time"
            )
            assert retry_count == 2, "the close event should retain retry count"
            metrics_calls += 1
            return expected_metrics

        def capture_log(stage: str, level: str, message: str, metrics: object) -> None:
            """Record the public log event passed to the emission boundary."""
            observed_events.append(("log", stage, level, message, metrics))

        def capture_span(
            span: str, lifecycle: str, outcome: str, metrics: object
        ) -> None:
            """Record the trace event passed to the emission boundary."""
            observed_events.append(("span", span, lifecycle, outcome, metrics))

        def capture_telemetry(stage: str, outcome: str, metrics: object) -> None:
            """Record the telemetry event passed to the emission boundary."""
            observed_events.append(("telemetry", stage, outcome, "", metrics))

        monkeypatch.setattr(logging_module, "elapsed_metrics", fixed_elapsed_metrics)
        monkeypatch.setattr(logging_module, "log_event", capture_log)
        monkeypatch.setattr(logging_module, "emit_span", capture_span)
        monkeypatch.setattr(logging_module, "emit_telemetry", capture_telemetry)

        logging_module.log_and_close(
            "download",
            "success",
            4.5,
            message="download complete",
            retry_count=2,
        )

        assert len(observed_events) == 3, "close should emit one record per channel"
        log_event, span_event, telemetry_event = observed_events
        assert tuple(event[0] for event in observed_events) == (
            "log",
            "span",
            "telemetry",
        ), "the log must precede the paired span and telemetry close events"
        assert log_event[1:4] == ("download", "info", "download complete"), (
            "the log should carry the operation details"
        )
        assert span_event[1:4] == ("download", "finish", "success"), (
            "the span should close the successful operation"
        )
        assert telemetry_event[1:3] == ("download", "success"), (
            "telemetry should report the successful operation"
        )
        assert all(event[4] is expected_metrics for event in observed_events), (
            "all channels should receive the same metric snapshot"
        )
        assert metrics_calls == 1, "the close boundary must measure elapsed time once"


class TestInstallerTelemetry:
    """Exercise the installer telemetry contract."""

    def test_installer_emits_success_telemetry_without_sensitive_labels(
        self,
        tmp_path: Path,
        successful_install: InstallOutcome,
    ) -> None:
        """Successful installs must emit bounded telemetry without paths or URLs."""
        result, release_root = successful_install

        assert result.returncode == 0, result.stdout + result.stderr
        telemetry = _telemetry_lines(result.stderr)
        for stage, outcome in (
            ("prepare", "start"),
            ("prepare", "success"),
            ("install", "start"),
            ("download", "start"),
            ("download", "success"),
            ("publish", "start"),
            ("publish", "success"),
            ("verify", "start"),
            ("verify", "success"),
            ("install", "success"),
        ):
            assert any(
                f"stage={stage} outcome={outcome}" in line for line in telemetry
            ), f"missing telemetry for stage={stage} outcome={outcome}"
        assert all(str(tmp_path) not in line for line in telemetry), (
            "telemetry labels must not include temporary install paths"
        )
        assert all(release_root.as_uri() not in line for line in telemetry), (
            "telemetry labels must not include raw release URLs"
        )

    def test_installer_emits_operation_spans_without_sensitive_attributes(
        self,
        tmp_path: Path,
        successful_install: InstallOutcome,
    ) -> None:
        """Successful installs must emit bounded spans for every operation boundary."""
        result, release_root = successful_install

        assert result.returncode == 0, result.stdout + result.stderr
        spans = _trace_lines(result.stderr)
        for span in ("prepare", "download", "extract", "publish", "verify", "install"):
            assert any(
                f"span={span} lifecycle=start outcome=start" in line for line in spans
            ), f"missing start span for {span}"
            assert any(
                f"span={span} lifecycle=finish outcome=success" in line
                for line in spans
            ), f"missing success finish span for {span}"
        assert all(
            re.search(r"duration_ms=\d+ retry_count=\d+", line) for line in spans
        ), "every span line must include bounded duration and retry metrics"
        assert all(str(tmp_path) not in line for line in spans), (
            "span attributes must not include temporary install paths"
        )
        assert all(release_root.as_uri() not in line for line in spans), (
            "span attributes must not include raw release URLs"
        )

    def test_installer_emits_download_retry_telemetry(self, tmp_path: Path) -> None:
        """Transient downloads must emit retry telemetry with bounded counters."""
        result = _run_retrying_download_install(tmp_path)

        assert result.returncode == 0, result.stdout + result.stderr
        assert re.search(
            r"telemetry=installer stage=download outcome=retry "
            r"duration_ms=\d+ retry_count=1",
            result.stderr,
        ), "Assertion condition failed"
        assert re.search(
            r"telemetry=installer stage=download outcome=success "
            r"duration_ms=\d+ retry_count=1",
            result.stderr,
        ), "Assertion condition failed"

    def test_installer_emits_retry_count_on_download_span(self, tmp_path: Path) -> None:
        """Download spans must include elapsed time and bounded retry counts."""
        result = _run_retrying_download_install(tmp_path)

        assert result.returncode == 0, result.stdout + result.stderr
        assert re.search(
            r"trace=installer span=download lifecycle=finish outcome=success "
            r"duration_ms=\d+ retry_count=1",
            result.stderr,
        ), "Assertion condition failed"

    def test_installer_emits_download_failure_telemetry_without_paths(
        self,
        tmp_path: Path,
        stale_release_install: InstallOutcome,
    ) -> None:
        """Download failures must emit failure telemetry without path-like labels."""
        result, release_root = stale_release_install

        assert result.returncode != 0, result.stdout + result.stderr
        _assert_failure_telemetry_without_paths(
            result.stderr,
            required_outcomes=(("download", "failure"),),
            forbidden_outcomes=(("download", "retry"),),
            forbidden_values=(str(tmp_path), release_root.as_uri()),
        )

    def test_installer_emits_download_failure_span_without_paths(
        self,
        tmp_path: Path,
        stale_release_install: InstallOutcome,
    ) -> None:
        """Download failure spans must carry bounded elapsed and retry metrics."""
        result, release_root = stale_release_install

        assert result.returncode != 0, result.stdout + result.stderr
        spans = _trace_lines(result.stderr)
        assert any(
            re.fullmatch(
                r"trace=installer span=download lifecycle=finish outcome=failure "
                r"duration_ms=\d+ retry_count=0",
                line,
            )
            for line in spans
        ), "missing download failure finish span with duration and consumed retries"
        assert all(str(tmp_path) not in line for line in spans), (
            "download failure span attributes must not include temporary install paths"
        )
        assert all(release_root.as_uri() not in line for line in spans), (
            "download failure span attributes must not include raw release URLs"
        )

    def test_installer_emits_publish_failure_telemetry_without_paths(
        self,
        occupied_install: OccupiedInstallOutcome,
    ) -> None:
        """Publish failures must emit bounded telemetry without install paths."""
        result, release_root, install_dir = occupied_install

        assert result.returncode != 0, result.stdout + result.stderr
        _assert_failure_telemetry_without_paths(
            result.stderr,
            required_outcomes=(
                ("publish", "failure"),
                ("install", "failure"),
            ),
            forbidden_values=(str(install_dir), release_root.as_uri()),
        )

    def test_installer_emits_failure_span_without_paths(
        self,
        occupied_install: OccupiedInstallOutcome,
    ) -> None:
        """Failure spans must stay bounded and omit path-like values."""
        result, release_root, install_dir = occupied_install

        assert result.returncode != 0, result.stdout + result.stderr
        spans = _trace_lines(result.stderr)
        assert any(
            re.fullmatch(
                r"trace=installer span=publish lifecycle=finish outcome=failure "
                r"duration_ms=\d+ retry_count=0",
                line,
            )
            for line in spans
        ), "missing publish failure finish span with duration and retry metrics"
        assert any(
            re.fullmatch(
                r"trace=installer span=install lifecycle=finish outcome=failure "
                r"duration_ms=\d+ retry_count=0",
                line,
            )
            for line in spans
        ), "missing install failure finish span with duration and retry metrics"
        assert all(str(install_dir) not in line for line in spans), (
            "failure span attributes must not include install directories"
        )
        assert all(release_root.as_uri() not in line for line in spans), (
            "failure span attributes must not include raw release URLs"
        )

    def test_verify_failure_telemetry(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Verification failures must emit bounded failure telemetry."""
        installer = load_installer_module()

        def fail_run(*args: object, **kwargs: object) -> object:
            """Return a failed command result without exposing command details."""
            del args, kwargs
            return installer.CommandResult(1, "", "failed", ("coderabbit", "-V"))

        verify_module = loaded_installer_sibling("coderabbit_install_verify")
        monkeypatch.setattr(verify_module, "run_command", fail_run)
        source = tmp_path / "source"
        source.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

        with pytest.raises(installer.InstallerError):
            installer._verify_and_report(tmp_path, source)

        stderr = capsys.readouterr().err
        expected_fragments = (
            "telemetry=installer stage=verify outcome=start",
            "telemetry=installer stage=verify outcome=failure",
            "trace=installer span=verify lifecycle=start outcome=start",
        )
        missing_fragments = tuple(
            fragment for fragment in expected_fragments if fragment not in stderr
        )
        assert not missing_fragments, (
            f"verification telemetry is missing fragments: {missing_fragments!r}"
        )
        assert re.search(
            r"trace=installer span=verify lifecycle=finish outcome=failure "
            r"duration_ms=\d+ retry_count=0",
            stderr,
        ), "missing span for span=verify lifecycle=finish outcome=failure"
        assert str(tmp_path) not in "\n".join(_telemetry_lines(stderr)), (
            "verify telemetry must not include install paths"
        )
        assert str(tmp_path) not in "\n".join(_trace_lines(stderr)), (
            "verify spans must not include install paths"
        )
