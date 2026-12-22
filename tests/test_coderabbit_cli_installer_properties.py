"""Property tests for CodeRabbit installer utility invariants."""

from __future__ import annotations

import math
import re
import string
import tempfile
import typing as typ
from pathlib import Path

import pytest
from coderabbit_installer_path_strategies import SAFE_PATH_COMPONENTS
from coderabbit_installer_test_utils import (
    load_installer_module,
    loaded_installer_sibling,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    import types

    from hypothesis.strategies import DrawFn

# No deadline: these examples do file work, so their time tracks machine load.
FILE_WORK = settings(
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
TIMESTAMP_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")


def is_invalid_retry_value(value: str) -> bool:
    """Return whether retry parsing should reject a string value."""
    try:
        int(value, 10)
    except ValueError:
        return True
    return False


INVALID_RETRY_VALUES = st.text(
    alphabet=st.characters(
        blacklist_categories=("Cs",),
        blacklist_characters="\x00",
    ),
    min_size=1,
    max_size=8,
).filter(is_invalid_retry_value)
ARCHIVE_NAME_TEXT = st.text(
    alphabet=st.characters(
        blacklist_categories=("Cs",),
        blacklist_characters="\x00",
    ),
    max_size=16,
)
UNSAFE_ARCHIVE_NAMES = st.one_of(
    st.text(min_size=0, max_size=12).map(lambda suffix: f"../{suffix}"),
    st.text(min_size=0, max_size=12).map(lambda suffix: f"/{suffix}"),
    st.text(min_size=0, max_size=12).map(lambda suffix: f"C:/{suffix}"),
    st.lists(SAFE_PATH_COMPONENTS, min_size=0, max_size=2).map(
        lambda parts: "/".join([*parts, "..", "coderabbit"])
    ),
)


class TestParseRetryCount:
    """Exercise the parse retry count contract."""

    @pytest.fixture(scope="class")
    @staticmethod
    def installer() -> types.ModuleType:
        """Load the installer once per class rather than per generated example."""
        return load_installer_module()

    @given(value=st.one_of(st.none(), st.just(""), INVALID_RETRY_VALUES))
    def test_parse_retry_count_uses_default_for_missing_or_invalid_values(
        self,
        installer: types.ModuleType,
        value: str | None,
    ) -> None:
        """Retry parsing must fall back to the default for invalid values."""
        assert installer.parse_retry_count(value) == installer.DEFAULT_RETRIES, (
            "Assertion condition failed"
        )

    @given(value=st.integers(max_value=0))
    def test_parse_retry_count_coerces_non_positive_numbers_to_one(
        self, installer: types.ModuleType, value: int
    ) -> None:
        """Retry parsing must coerce zero and negative values to one attempt."""
        assert installer.parse_retry_count(str(value)) == 1, (
            "Assertion condition failed"
        )

    @given(value=st.integers(min_value=1, max_value=10))
    def test_parse_retry_count_preserves_positive_numbers(
        self, installer: types.ModuleType, value: int
    ) -> None:
        """Retry parsing must preserve positive integer values."""
        assert installer.parse_retry_count(str(value)) == value, (
            "Assertion condition failed"
        )

    @given(value=st.integers(min_value=11, max_value=1000))
    def test_parse_retry_count_caps_large_positive_numbers(
        self, installer: types.ModuleType, value: int
    ) -> None:
        """Retry parsing must cap large positive values."""
        assert installer.parse_retry_count(str(value)) == 10, (
            "Assertion condition failed"
        )


@given(value=st.floats(allow_nan=True, allow_infinity=True))
def test_parse_timeout_seconds_rejects_non_positive_or_non_finite_values(
    value: float,
) -> None:
    """Timeout parsing must only preserve positive finite values."""
    installer = load_installer_module()
    parsed = installer.parse_timeout_seconds(str(value))

    if math.isfinite(value) and value > 0:
        assert parsed == value, "Assertion condition failed"
    else:
        assert parsed == installer.DEFAULT_TIMEOUT_SECONDS, "Assertion condition failed"


@given(
    started_at=st.floats(min_value=0.0, max_value=10**6, allow_nan=False),
    finished_at=st.floats(min_value=0.0, max_value=10**6, allow_nan=False),
)
def test_elapsed_ms_returns_non_negative_duration(
    started_at: float, finished_at: float
) -> None:
    """Elapsed duration calculation must never return negative values."""
    installer = load_installer_module()

    assert installer.elapsed_ms(started_at, finished_at) >= 0, (
        "Assertion condition failed"
    )


@given(
    failures_before_success=st.integers(min_value=0, max_value=4),
    max_attempts=st.integers(min_value=1, max_value=5),
)
@settings(FILE_WORK, max_examples=25)
def test_download_file_retries_until_success_or_exhaustion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failures_before_success: int,
    max_attempts: int,
) -> None:
    """Download retry behaviour must stop at success or configured exhaustion."""
    installer = load_installer_module()
    attempts = 0
    retry_delays: list[float] = []

    def fake_fetch(url: str, dest: Path, timeout_seconds: float) -> None:
        """Fail the configured number of downloads before writing success."""
        del url, timeout_seconds
        nonlocal attempts
        attempts += 1
        if attempts <= failures_before_success:
            msg = "temporary failure"
            raise OSError(msg)
        dest.write_text("ok\n", encoding="utf-8")

    http_module = loaded_installer_sibling("coderabbit_install_http")
    monkeypatch.setattr(http_module, "_fetch_to_path", fake_fetch)
    monkeypatch.setattr(http_module.time, "sleep", retry_delays.append)

    target = tmp_path / "downloaded"
    if failures_before_success < max_attempts:
        installer.download_file(
            "https://example.test/archive.zip",
            target,
            max_attempts=max_attempts,
        )
        assert target.read_text(encoding="utf-8") == "ok\n", (
            "Assertion condition failed"
        )
        assert attempts == failures_before_success + 1, "Assertion condition failed"
    else:
        with pytest.raises(installer.InstallerError):
            installer.download_file(
                "https://example.test/archive.zip",
                target,
                max_attempts=max_attempts,
            )
        assert attempts == max_attempts, "Assertion condition failed"
    expected_retries = min(failures_before_success, max_attempts - 1)
    assert retry_delays == [
        min(2 ** (attempt - 1), http_module.MAX_RETRY_DELAY_SECONDS)
        for attempt in range(1, expected_retries + 1)
    ], "Assertion condition failed"


# ``int(value, 10)`` accepts signs, underscores between digits, surrounding
# whitespace, and Unicode decimal digits. ASCII letters and punctuation minus
# the sign and separator characters contain none of those, so every generated
# value is genuinely invalid.
INVALID_RETRY_ALPHABET = "".join(
    character
    for character in string.ascii_letters + string.punctuation
    if character not in "+-_"
)
INVALID_RETRY_TEXT = st.text(alphabet=INVALID_RETRY_ALPHABET, min_size=1, max_size=8)


@st.composite
def retry_budgets(draw: DrawFn) -> tuple[str, int]:
    """Return a raw retry setting and the exact attempt budget it selects."""
    return draw(
        st.one_of(
            INVALID_RETRY_TEXT.map(lambda raw: (raw, 3)),
            st.just(("", 3)),
            st.integers(min_value=-1000, max_value=0).map(lambda raw: (str(raw), 1)),
            st.integers(min_value=1, max_value=10).map(lambda raw: (str(raw), raw)),
            st.integers(min_value=11, max_value=1000).map(lambda raw: (str(raw), 10)),
        )
    )


@given(retry_budget=retry_budgets())
@settings(FILE_WORK, max_examples=40)
def test_download_file_spends_exactly_the_parsed_retry_budget(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    retry_budget: tuple[str, int],
) -> None:
    """A raw retry setting must select its documented failed-attempt budget."""
    raw_retry_value, expected_attempts = retry_budget
    installer = load_installer_module()
    http_module = loaded_installer_sibling("coderabbit_install_http")
    assert (installer.DEFAULT_RETRIES, http_module.MAX_RETRIES) == (3, 10), (
        "generated retry budgets must match the installer's documented bounds"
    )
    fetch_calls: list[str] = []
    sleep_calls: list[float] = []

    def failing_fetch(url: str, dest: Path, timeout_seconds: float) -> None:
        """Write a partial download, record the attempt, then fail it."""
        del timeout_seconds
        fetch_calls.append(url)
        dest.write_text(f"partial-{len(fetch_calls)}", encoding="utf-8")
        msg = "temporary failure"
        raise OSError(msg)

    max_attempts = installer.parse_retry_count(raw_retry_value)
    target = Path(tempfile.mkdtemp(dir=tmp_path)) / "archive.zip"

    with monkeypatch.context() as patch:
        patch.setattr(http_module, "_fetch_to_path", failing_fetch)
        patch.setattr(http_module.time, "sleep", sleep_calls.append)
        with pytest.raises(installer.InstallerError):
            installer.download_file(
                "https://example.test/archive.zip",
                target,
                max_attempts=max_attempts,
            )

    assert max_attempts == expected_attempts, (
        f"retry setting {raw_retry_value!r} must select {expected_attempts} attempts"
    )
    assert len(fetch_calls) == expected_attempts, (
        f"retry setting {raw_retry_value!r} must attempt the download "
        f"{expected_attempts} times"
    )
    assert len(sleep_calls) == expected_attempts - 1, (
        "a retry budget must back off between attempts without sleeping after "
        "the final failure"
    )
    # ``download_file`` stages into a caller-owned directory and does not clean
    # the failing destination itself, so the last marker proves every attempt
    # wrote to the same path and no attempt ran after the budget was spent.
    assert target.read_text(encoding="utf-8") == f"partial-{expected_attempts}", (
        "each retry must overwrite the same destination exactly once"
    )


@given(retry_budget=retry_budgets())
@settings(FILE_WORK, max_examples=20)
def test_failed_download_without_a_written_byte_leaves_no_destination(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    retry_budget: tuple[str, int],
) -> None:
    """A failure before any byte is written must leave no destination file."""
    raw_retry_value, expected_attempts = retry_budget
    installer = load_installer_module()
    http_module = loaded_installer_sibling("coderabbit_install_http")
    fetch_calls: list[str] = []

    def failing_fetch(url: str, dest: Path, timeout_seconds: float) -> None:
        """Fail before creating the destination, as a connection error does."""
        del dest, timeout_seconds
        fetch_calls.append(url)
        msg = "connection refused"
        raise OSError(msg)

    max_attempts = installer.parse_retry_count(raw_retry_value)
    target = Path(tempfile.mkdtemp(dir=tmp_path)) / "archive.zip"

    with monkeypatch.context() as patch:
        patch.setattr(http_module, "_fetch_to_path", failing_fetch)
        patch.setattr(http_module.time, "sleep", lambda _delay: None)
        with pytest.raises(installer.InstallerError):
            installer.download_file(
                "https://example.test/archive.zip",
                target,
                max_attempts=max_attempts,
            )

    assert len(fetch_calls) == expected_attempts, (
        f"retry setting {raw_retry_value!r} must attempt the download "
        f"{expected_attempts} times"
    )
    assert not target.exists(), (
        "a download that fails before writing must not create a destination file"
    )


def test_timestamp_utc_preserves_public_log_format() -> None:
    """Timestamp output must stay in the installer log timestamp format."""
    installer = load_installer_module()

    assert TIMESTAMP_PATTERN.fullmatch(installer.timestamp_utc()), (
        "Assertion condition failed"
    )


class TestArchiveMemberSafety:
    """Exercise the archive member safety contract."""

    @given(filename=UNSAFE_ARCHIVE_NAMES)
    def test_archive_member_safety_rejects_traversal_names(self, filename: str) -> None:
        """Archive member safety must reject generated escape paths."""
        load_installer_module()
        archive_module = loaded_installer_sibling("coderabbit_install_archive")

        assert archive_module._has_unsafe_archive_name(filename), (
            "Assertion condition failed"
        )

    @given(
        prefix=ARCHIVE_NAME_TEXT,
        separator=st.sampled_from(("/", "\\")),
        suffix=ARCHIVE_NAME_TEXT,
    )
    def test_archive_member_safety_rejects_any_parent_component(
        self,
        prefix: str,
        separator: str,
        suffix: str,
    ) -> None:
        """Archive member safety must reject arbitrary traversal components."""
        load_installer_module()
        archive_module = loaded_installer_sibling("coderabbit_install_archive")

        filename = f"{prefix}{separator}..{separator}{suffix}"

        assert archive_module._has_unsafe_archive_name(filename), (
            "Assertion condition failed"
        )


DIAGNOSTIC_TEXT = st.one_of(st.text(), st.text(min_size=501, max_size=1000))


@given(stderr=DIAGNOSTIC_TEXT, stdout=DIAGNOSTIC_TEXT)
def test_bounded_diagnostic_is_single_line_and_bounded(
    stderr: str, stdout: str
) -> None:
    """A bounded diagnostic must be single-line and capped before the suffix."""
    installer = load_installer_module()
    verify_module = loaded_installer_sibling("coderabbit_install_verify")
    result = installer.CommandResult(1, stdout, stderr, ("coderabbit", "-V"))

    diagnostic = verify_module._bounded_diagnostic(result)
    detail = " ".join((stderr.strip() or stdout.strip()).split())

    assert "\n" not in diagnostic and "\r" not in diagnostic, (
        "a diagnostic must be a single line"
    )
    assert len(diagnostic) <= verify_module.DIAGNOSTIC_LIMIT + 3, (
        "a diagnostic must be capped at the limit plus its suffix"
    )
    if len(detail) <= verify_module.DIAGNOSTIC_LIMIT:
        assert diagnostic == detail, (
            "text within the limit must be returned without a suffix"
        )
