"""Property tests for parallel-safe Molecule instance suffix generation.

The Makefile generates `MOLECULE_INSTANCE_SUFFIX` from the user, branch, and
make process id. These tests exercise that pipeline's contract directly: every
generated suffix must be container-safe, bounded, and unique per make process.
"""

import re

from hypothesis import assume, given
from hypothesis import strategies as st
from test_molecule_parallel import (
    MOLECULE_INSTANCE_SUFFIX_MAX_LENGTH,
    generated_molecule_suffix,
)

MOLECULE_SUFFIX_PATTERN = re.compile(r"^[a-zA-Z0-9_.-]+$")
SAFE_SUFFIX_CHARACTERS = (
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-"
)


@given(
    user=st.text(min_size=0, max_size=80),
    branch=st.text(min_size=0, max_size=80),
    process_id=st.integers(min_value=1, max_value=999_999),
)
def test_generated_molecule_suffix_is_container_safe(
    user: str, branch: str, process_id: int
) -> None:
    """Generated suffixes must fit Podman names and Molecule fact-cache paths."""
    suffix = generated_molecule_suffix(user, branch, process_id)

    assert len(suffix) <= MOLECULE_INSTANCE_SUFFIX_MAX_LENGTH, (
        "Assertion condition failed"
    )
    assert MOLECULE_SUFFIX_PATTERN.fullmatch(suffix), "Assertion condition failed"


@given(
    user=st.text(alphabet=SAFE_SUFFIX_CHARACTERS, min_size=1, max_size=12),
    branch=st.text(alphabet=SAFE_SUFFIX_CHARACTERS, min_size=1, max_size=12),
    process_id=st.integers(min_value=1, max_value=999_999),
)
def test_generated_molecule_suffix_preserves_safe_characters(
    user: str, branch: str, process_id: int
) -> None:
    """Safe suffix characters should pass through the Makefile sanitiser."""
    assert generated_molecule_suffix(user, branch, process_id) == (
        f"{user}-{branch}-{process_id}"
    ), "Assertion condition failed"


@given(
    user=st.text(alphabet=SAFE_SUFFIX_CHARACTERS, min_size=1, max_size=8),
    branch=st.text(alphabet=SAFE_SUFFIX_CHARACTERS, min_size=1, max_size=8),
    first_process_id=st.integers(min_value=1, max_value=99_999),
    second_process_id=st.integers(min_value=1, max_value=99_999),
)
def test_generated_molecule_suffix_changes_for_parallel_processes(
    user: str, branch: str, first_process_id: int, second_process_id: int
) -> None:
    """Different make process ids should produce different short suffixes."""
    assume(first_process_id != second_process_id)

    assert generated_molecule_suffix(user, branch, first_process_id) != (
        generated_molecule_suffix(user, branch, second_process_id)
    ), "Assertion condition failed"


@given(
    user=st.text(alphabet=SAFE_SUFFIX_CHARACTERS, min_size=40, max_size=80),
    branch=st.text(alphabet=SAFE_SUFFIX_CHARACTERS, min_size=40, max_size=80),
    first_process_id=st.integers(min_value=1, max_value=99_999),
    second_process_id=st.integers(min_value=1, max_value=99_999),
)
def test_generated_molecule_suffix_preserves_pid_under_truncation(
    user: str, branch: str, first_process_id: int, second_process_id: int
) -> None:
    """OS process ids provide uniqueness, so truncation must retain them."""
    assume(first_process_id != second_process_id)

    first_suffix = generated_molecule_suffix(user, branch, first_process_id)
    second_suffix = generated_molecule_suffix(user, branch, second_process_id)

    assert first_suffix.endswith(f"-{first_process_id}"), "Assertion condition failed"
    assert second_suffix.endswith(f"-{second_process_id}"), "Assertion condition failed"
    assert first_suffix != second_suffix, "Assertion condition failed"
