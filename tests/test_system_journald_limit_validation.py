"""Behaviour tests for the system role's journald limit validation."""

from __future__ import annotations

from pathlib import Path

import pytest
from role_harness import FailedRoleResult
from system_journald_fake_systemctl import read_systemctl_calls
from system_journald_role_support import (
    DROPIN_NAME,
    failure_messages,
    prepare_case,
    role_variables,
)

SIZE_VARIABLES = (
    "system_journald_max_use",
    "system_journald_keep_free",
    "system_journald_max_file_size",
)
MAX_FILES_REFUSED = (
    (0, "zero"),
    (-1, "negative"),
    (100001, "above-range"),
    (True, "boolean"),
    ("100", "string"),
)
INVALID_SIZES = (
    ("", "empty"),
    ("0", "zero"),
    ("012G", "leading-zero"),
    ("-1G", "negative"),
    ("+1G", "plus"),
    ("1.5G", "fraction"),
    ("1g", "lowercase-unit"),
    ("1B", "unsupported-unit"),
    ("1GG", "double-unit"),
    ("1 G", "space-before-unit"),
    (" 1G", "leading-space"),
    ("1G ", "trailing-space"),
    ("1G\n", "trailing-newline"),
    ("1G\n2G", "embedded-newline"),
    ("100000G", "six-digits"),
    ("1_000G", "underscore"),
    ("infinity", "infinity"),
    ("1K2M", "two-units"),
    ("32GB", "gigabyte-b"),
    ("32GiB", "gibibyte"),
    ("10%", "percent"),
    ("%h", "percent-h"),
    ("$HOME", "home"),
    ("32G\nStorage=none", "newline-directive"),
    ("-1", "bare-negative"),
    ("32 G", "space-before-unit"),
)
SIZE_ERROR = "[system-journald-invalid-size]"
FILE_COUNT_ERROR = "[system-journald-invalid-file-count]"
INVALID_LIMIT_CASES = [
    pytest.param(variable, value, SIZE_ERROR, id=f"size-{variable}-{case_id}")
    for variable in SIZE_VARIABLES
    for value, case_id in INVALID_SIZES
] + [
    pytest.param(
        "system_journald_max_files",
        value,
        FILE_COUNT_ERROR,
        id=f"file-count-{case_id}",
    )
    for value, case_id in MAX_FILES_REFUSED
]


@pytest.mark.parametrize(
    ("max_use", "max_file_size"),
    [
        pytest.param("512M", "1G", id="one-file"),
        pytest.param("1G", "1G", id="one-file-equal"),
        pytest.param("2047M", "1G", id="just-below-two-files"),
    ],
)
def test_a_budget_below_twice_the_file_size_is_refused(
    tmp_path: Path, max_use: str, max_file_size: str
) -> None:
    """Journald would raise a too-small SystemMaxUse, so the role refuses it."""
    case = prepare_case(tmp_path)
    result = case.harness.converge(
        role_variables(
            case.directory,
            system_journald_max_use=max_use,
            system_journald_max_file_size=max_file_size,
        )
    )

    assert isinstance(result, FailedRoleResult), result
    assert result.failed_count == 1, "the cross-field gate alone must fail"
    messages = failure_messages(case.events)
    assert any(
        "[system-journald-invalid-size]" in message and "twice" in message
        for message in messages
    ), f"the failure must name the journald file-size floor; got {messages}"
    assert not case.directory.exists(), "a refused run must not create the directory"
    assert not (case.directory / DROPIN_NAME).exists(), (
        "a refused run must not write the drop-in"
    )
    assert read_systemctl_calls(case.calls) == [], (
        "a refused run must not probe or restart the service"
    )


@pytest.mark.parametrize(
    ("max_use", "max_file_size"),
    [
        pytest.param("512K", "256K", id="max-use-below-1M"),
        pytest.param("1M", "256K", id="file-size-below-512K"),
        pytest.param("16G", "8G", id="file-size-above-4G"),
    ],
)
def test_a_size_systemd_would_clamp_is_refused(
    tmp_path: Path, max_use: str, max_file_size: str
) -> None:
    """Systemd raises or caps these values, so the role refuses them."""
    case = prepare_case(tmp_path)
    result = case.harness.converge(
        role_variables(
            case.directory,
            system_journald_max_use=max_use,
            system_journald_max_file_size=max_file_size,
        )
    )

    assert isinstance(result, FailedRoleResult), result
    assert result.failed_count == 1, "the systemd-bounds gate alone must fail"
    messages = failure_messages(case.events)
    assert any(
        SIZE_ERROR in message and "systemd" in message for message in messages
    ), f"the failure must explain the systemd bound; got {messages}"
    assert not case.directory.exists(), "a refused run must not create the directory"
    assert not (case.directory / DROPIN_NAME).exists(), (
        "a refused run must not write the drop-in"
    )


@pytest.mark.parametrize(
    ("max_use", "max_file_size"),
    [
        pytest.param("1M", "512K", id="minimums"),
        pytest.param("8G", "4G", id="maximum-file-size"),
    ],
)
def test_a_size_systemd_can_honour_is_accepted(
    tmp_path: Path, max_use: str, max_file_size: str
) -> None:
    """The exact systemd bounds and the compact-mode file cap are accepted."""
    case = prepare_case(tmp_path)
    result = case.harness.converge(
        role_variables(
            case.directory,
            system_journald_max_use=max_use,
            system_journald_max_file_size=max_file_size,
        )
    )

    assert result.is_successful(), result
    persisted = (case.directory / DROPIN_NAME).read_text(encoding="utf-8")
    assert f"SystemMaxUse={max_use}" in persisted, persisted
    assert f"SystemMaxFileSize={max_file_size}" in persisted, persisted


@pytest.mark.parametrize(("variable", "value", "category"), INVALID_LIMIT_CASES)
def test_an_invalid_limit_never_reaches_the_host(
    tmp_path: Path, variable: str, value: object, category: str
) -> None:
    """A malformed limit fails the role's gate before any write or service call."""
    case = prepare_case(tmp_path)
    result = case.harness.converge(role_variables(case.directory, **{variable: value}))

    assert isinstance(result, FailedRoleResult), (
        f"{variable}={value!r} must fail the role's validation"
    )
    assert result.failed_count == 1, "the validation task alone must fail"
    messages = failure_messages(case.events)
    assert any(category in message and variable in message for message in messages), (
        f"the failure must name {variable} with {category}; got {messages}"
    )
    assert not case.directory.exists(), "a refused run must not create the directory"
    assert not (case.directory / DROPIN_NAME).exists(), (
        "a refused run must not write the drop-in"
    )
    assert read_systemctl_calls(case.calls) == [], (
        "a refused run must not probe or restart the service"
    )
