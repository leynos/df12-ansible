"""Structured logging tests for the CodeRabbit CLI installer.

The installer writes structured stderr records that Ansible captures when role
validation fails. These tests isolate the logging helpers and one end-to-end
failure path so message escaping, timing fields, and install-stage diagnostics
stay compatible with the role assertions and troubleshooting documentation.
"""

import re
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_events import (
    escape_log_message,
)
from coderabbit_installer_log_redaction import redact_structured_logs
from coderabbit_installer_test_utils import (
    load_installer_module,
    loaded_installer_sibling,
    run_installer,
    transient_release_server,
    write_default_release_fixture,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("plain", "plain"),
        ('say "hi"', 'say \\"hi\\"'),
        ("back\\slash", "back\\\\slash"),
        ("line\nfeed", "line\\nfeed"),
        ("carriage\rreturn", "carriage\\rreturn"),
        ('both\\"\n\r', 'both\\\\\\"\\n\\r'),
    ],
)
def test_escape_log_message_matches_fixed_sequences(raw: str, expected: str) -> None:
    """The log escaper must produce the documented fixed escape sequences."""
    escaped = escape_log_message(raw)

    assert escaped == expected, f"escaped {raw!r} as {escaped!r}, expected {expected!r}"


class TestTelemetryEventValidation:
    """Exercise the telemetry event validation contract."""

    @pytest.mark.parametrize(
        ("event_type", "kwargs", "expected"),
        [
            (
                "TelemetryEvent",
                {
                    "stage": "download",
                    "outcome": "success",
                    "duration_ms": 17,
                    "retry_count": 2,
                },
                (
                    "telemetry=installer stage=download outcome=success "
                    "duration_ms=17 retry_count=2"
                ),
            ),
            (
                "SpanEvent",
                {
                    "span": "download",
                    "lifecycle": "finish",
                    "outcome": "success",
                    "duration_ms": 17,
                    "retry_count": 2,
                },
                (
                    "trace=installer span=download lifecycle=finish outcome=success "
                    "duration_ms=17 retry_count=2"
                ),
            ),
        ],
    )
    def test_structured_event_formats_bounded_public_output(
        self,
        event_type: str,
        kwargs: dict[str, object],
        expected: str,
    ) -> None:
        """Structured event types must render bounded public output."""
        load_installer_module()
        logging_module = loaded_installer_sibling("coderabbit_install_logging")
        event_class = getattr(logging_module, event_type)

        assert event_class(**kwargs).format() == expected, "Assertion condition failed"

    def test_telemetry_event_rejects_unbounded_labels(self) -> None:
        """TelemetryEvent must reject unbounded stage and outcome labels."""
        load_installer_module()
        logging_module = loaded_installer_sibling("coderabbit_install_logging")

        with pytest.raises(ValueError, match="unsupported telemetry stage"):
            logging_module.TelemetryEvent("tmp/path", "success")
        with pytest.raises(ValueError, match="unsupported telemetry outcome"):
            logging_module.TelemetryEvent("download", "file:///tmp/release")
        assert logging_module.TelemetryEvent(
            "download", "success", -1, -2
        ).format() == (
            "telemetry=installer stage=download outcome=success duration_ms=0 retry_count=0"
        ), "Assertion condition failed"

    def test_preparation_events_accept_bounded_labels(self) -> None:
        """Preparation events must accept their bounded stage and conflict outcome."""
        load_installer_module()
        logging_module = loaded_installer_sibling("coderabbit_install_logging")

        assert logging_module.TelemetryEvent("prepare", "conflict", 17).format() == (
            "telemetry=installer stage=prepare outcome=conflict duration_ms=17 retry_count=0"
        ), "Assertion condition failed"
        assert logging_module.SpanEvent(
            "prepare", "finish", "conflict", 17
        ).format() == (
            "trace=installer span=prepare lifecycle=finish outcome=conflict "
            "duration_ms=17 retry_count=0"
        ), "Assertion condition failed"
        with pytest.raises(
            ValueError, match="terminal preparation events require a start timestamp"
        ):
            logging_module.emit_preparation_events("failure")

    def test_span_event_rejects_unbounded_attributes(self) -> None:
        """SpanEvent must reject path-like span and outcome labels."""
        load_installer_module()
        logging_module = loaded_installer_sibling("coderabbit_install_logging")

        with pytest.raises(ValueError, match="unsupported span name"):
            logging_module.SpanEvent("private/download", "start", "start")
        with pytest.raises(ValueError, match="unsupported span lifecycle"):
            logging_module.SpanEvent("download", "tmp/path", "start")
        with pytest.raises(ValueError, match="unsupported span outcome"):
            logging_module.SpanEvent("download", "finish", "https://example.test")


class TestInstallerStructuredLogging:
    """Structured logging assertions through installer process output."""

    def test_installer_emits_success_stage_logs(self, tmp_path: Path, snapshot) -> None:
        """Successful installs must emit timed stage events."""
        release_root = tmp_path / "releases"
        write_default_release_fixture(release_root)
        result = run_installer(tmp_path, release_root)

        assert result.returncode == 0, result.stdout + result.stderr
        assert re.search(
            r"telemetry=installer stage=verify outcome=success "
            r"duration_ms=\d+ retry_count=0",
            result.stderr,
        ), "missing verify success telemetry with duration and retry metrics"
        for stage, message in (
            ("download", "completed CodeRabbit CLI artifact download"),
            ("extract", "extracted CodeRabbit CLI archive"),
            ("verify", "verified CodeRabbit CLI install"),
            ("install", "completed CodeRabbit CLI install"),
        ):
            assert re.search(
                rf"\d{{4}}-\d{{2}}-\d{{2}}T\d{{2}}:\d{{2}}:\d{{2}}Z "
                rf"stage={stage} level=info duration_ms=\d+ retry_count=\d+ "
                rf'message="{message}"',
                result.stderr,
            ), f"missing public log event for stage={stage} message={message}"
        assert redact_structured_logs(result.stderr) == snapshot, (
            "Assertion condition failed"
        )

    def test_installer_reports_retry_timing_publicly(
        self, tmp_path: Path, snapshot
    ) -> None:
        """Transient download failures must report warning and success logs."""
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
        ), "missing download retry warning log with consumed retry count"
        assert re.search(
            r"stage=download level=info duration_ms=\d+ retry_count=1 "
            r'message="completed CodeRabbit CLI artifact download"',
            result.stderr,
        ), "missing download success log with consumed retry count"
        assert re.search(
            r"telemetry=installer stage=download outcome=retry "
            r"duration_ms=\d+ retry_count=1",
            result.stderr,
        ), "missing download retry telemetry with duration and retry metrics"
        assert redact_structured_logs(result.stderr) == snapshot, (
            "Assertion condition failed"
        )

    def test_installer_escapes_structured_log_messages(self, tmp_path: Path) -> None:
        """Installer logs must keep escaped messages on a single structured line."""
        release_root = tmp_path / "releases"
        install_dir = tmp_path / 'home/quoted"line\nslash\\part'
        write_default_release_fixture(release_root)
        (install_dir / "coderabbit").mkdir(parents=True)
        result = run_installer(
            tmp_path,
            release_root,
            {"CODERABBIT_INSTALL_DIR": str(install_dir)},
        )

        expected_message = (
            f"install target is a directory: {install_dir / 'coderabbit'}"
        )
        expected_message = (
            expected_message
            .replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
        )
        log_lines = [
            line
            for line in result.stderr.splitlines()
            if "stage=install level=error" in line
        ]
        assert result.returncode != 0, "Assertion condition failed"
        assert len(log_lines) == 1, "Assertion condition failed"
        assert f'message="{expected_message}"' in log_lines[0], (
            "Assertion condition failed"
        )
