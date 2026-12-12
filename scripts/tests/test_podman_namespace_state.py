"""Unit tests for the user-namespace probe behind the mount decision.

The connection plugin's mount fast path is permitted rootless only inside
`podman unshare`, so whether this process has entered a container user
namespace is disabling evidence. What these tests pin is the polarity of that
reading and, more importantly, its failure mode: a namespace that cannot be
inspected must be reported as unstated, never as an entered one and never as
having been shown to fail. Reporting silence as "outside" would disable a
working fast path, which is the change this investigation exists to avoid.
"""

from __future__ import annotations

import subprocess
import typing as typ
from pathlib import Path

from podman_namespace_state import namespace_state, unshared

if typ.TYPE_CHECKING:
    import pytest

# The mapping the measured CI host's initial namespace reports, and one a
# `podman unshare` process reports: the first is not entered, the second is.
# The initial one is written as the kernel actually pads it, because a raw
# text comparison against a single-space form matches nothing and would report
# every process as having entered a namespace.
INITIAL_MAPPING: typ.Final = "         0          0 4294967295\n"
ENTERED_MAPPING: typ.Final = (
    "         0       1000          1\n         1     524288      65536\n"
)
# The identity mapping written without the kernel's column padding, which must
# still be recognized as the initial namespace.
UNPADDED_INITIAL_MAPPING: typ.Final = "0 0 4294967295\n"


def _proc(tmp_path: Path, mapping: str | None) -> Path:
    """Write a fake ``/proc`` whose ``self/uid_map`` is *mapping*.

    A mapping of ``None`` writes no file, standing in for a process whose
    namespace cannot be inspected.
    """
    root = tmp_path / "proc"
    (root / "self").mkdir(parents=True)
    if mapping is not None:
        (root / "self" / "uid_map").write_text(mapping, encoding="utf-8")
    return root


def _unshare_answers(
    monkeypatch: pytest.MonkeyPatch, output: str | None, *, fails: bool = False
) -> None:
    """Make `podman unshare` answer with *output*, or fail.

    Substituting the subprocess call rather than the process itself keeps the
    test off a real container runtime; only the boundary is mocked.
    """

    def _run(*args: object, **kwargs: object) -> object:
        """Stand in for `subprocess.run` over the `podman unshare` probe."""
        if fails:
            message = "no podman here"
            raise FileNotFoundError(message)
        return subprocess.CompletedProcess(args=[], returncode=0, stdout=output)

    monkeypatch.setattr("subprocess.run", _run)


class TestUnshared:
    """Polarity: which mapping means the fast path is permitted."""

    def test_identity_mapping_is_not_entered(self, tmp_path: Path) -> None:
        """An identity mapping is the initial namespace, where mount is refused."""
        assert unshared(_proc(tmp_path, INITIAL_MAPPING)) is False, (
            "an identity mapping is the initial namespace, not an entered one"
        )

    def test_other_mapping_is_entered(self, tmp_path: Path) -> None:
        """`podman unshare` remaps, and inside it the fast path is permitted."""
        assert unshared(_proc(tmp_path, ENTERED_MAPPING)) is True, (
            "a remapped namespace is an entered one"
        )

    def test_unreadable_mapping_is_unstated(self, tmp_path: Path) -> None:
        """Silence must not read as "outside", which would disable the fast path."""
        assert unshared(_proc(tmp_path, None)) is None, (
            "an uninspectable mapping must be unstated, not read as outside"
        )

    def test_unpadded_identity_mapping_is_not_entered(self, tmp_path: Path) -> None:
        """The comparison must not depend on the kernel's column width."""
        assert unshared(_proc(tmp_path, UNPADDED_INITIAL_MAPPING)) is False, (
            "an unpadded identity mapping is still the initial namespace"
        )


class TestNamespaceState:
    """The two facts together, including when the second cannot be observed."""

    def test_initial_namespace_with_a_differing_unshare(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The measured arrangement: outside, and entering would change the view."""
        _unshare_answers(monkeypatch, ENTERED_MAPPING)
        state = namespace_state(_proc(tmp_path, INITIAL_MAPPING))
        assert (state.user_namespace_entered, state.unshare_differs) == (False, True), (
            "an initial namespace and a differing unshare view must both be recorded"
        )

    def test_entered_namespace_is_reported_as_entered(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Inside `podman unshare` the probe must report the entered state."""
        _unshare_answers(monkeypatch, ENTERED_MAPPING)
        state = namespace_state(_proc(tmp_path, ENTERED_MAPPING))
        assert state.user_namespace_entered is True, (
            "a remapped namespace must be reported as entered"
        )
        assert state.unshare_differs is False, (
            "an entered process's view must not be said to differ from itself"
        )

    def test_unreadable_unshare_is_unstated_not_different(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A probe that cannot run must not report that entering changes anything."""
        _unshare_answers(monkeypatch, None, fails=True)
        state = namespace_state(_proc(tmp_path, INITIAL_MAPPING))
        assert state.user_namespace_entered is False, (
            "the process's own mapping is still readable and must be reported"
        )
        assert state.unshare_differs is None, (
            "an unobtainable unshare view must be unstated, not called different"
        )

    def test_unreadable_own_mapping_leaves_both_unstated(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The second fact compares the two, so it cannot survive a missing first."""
        _unshare_answers(monkeypatch, ENTERED_MAPPING)
        state = namespace_state(_proc(tmp_path, None))
        assert (state.user_namespace_entered, state.unshare_differs) == (None, None), (
            "a missing own mapping must leave both facts unstated"
        )

    def test_empty_unshare_output_is_unstated(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A runtime that answers with nothing has not been observed to differ."""
        _unshare_answers(monkeypatch, "")
        state = namespace_state(_proc(tmp_path, INITIAL_MAPPING))
        assert state.unshare_differs is None, (
            "empty output must be unstated, not read as a differing view"
        )
