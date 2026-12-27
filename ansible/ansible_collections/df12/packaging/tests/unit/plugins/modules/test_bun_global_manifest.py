"""Hold the one reader of the global manifest, and what its callers do with it.

A manifest that cannot be read is reported by the reader, raised by the
callers that cannot go on without it, and left to ``bun pm trust`` by the trust
decision. A member that is absent or of another shape holds nothing.
"""

from __future__ import annotations

import contextlib
import pathlib
import typing as typ
from unittest import mock

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_common,
    bun_trust,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_manifest_state import (
    ManifestState,
    Unread,
)
from ansible_collections.df12.packaging.plugins.modules import bun_global
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    run_module,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, ManifestState.NOT_INSTALLED),
        ("{", ManifestState.UNCLEAR),
        ("[]", ManifestState.WRONG_SHAPE),
        ("null", ManifestState.WRONG_SHAPE),
    ],
)
def test_the_reader_reports_and_never_raises(
    tmp_path: Path, text: str | None, expected: ManifestState
) -> None:
    """Every failure comes back as a state.

    Parameters
    ----------
    tmp_path : Path
        The global directory.
    text : str | None
        The manifest's text, or ``None`` for no file.
    expected : ManifestState
        The state to report.
    """
    if text is not None:
        (tmp_path / "package.json").write_text(text)

    found = bun_common.read_global_manifest(tmp_path)

    assert isinstance(found, Unread), found
    assert found.state is expected, text


def test_a_malformed_global_manifest_stops_a_plan_that_needs_it(
    tmp_path: Path,
) -> None:
    """The run cannot tell whether the package is trusted, and says why.

    Parameters
    ----------
    tmp_path : Path
        The global directory.
    """
    (tmp_path / "package.json").write_text("{")

    with pytest.raises(ValueError, match="does not contain valid JSON") as failure:
        bun_common.require_global_manifest(tmp_path)

    assert str(failure.value).startswith(str(tmp_path / "package.json")), (
        "the manifest is not named"
    )


def test_deciding_on_a_malformed_global_manifest_does_not_raise(
    tmp_path: Path,
) -> None:
    """``decide`` asks for trust and names the file.

    Parameters
    ----------
    tmp_path : Path
        The global directory.
    """
    (tmp_path / "package.json").write_text("{")

    verdict = bun_trust.decide(str(tmp_path), "tool")

    assert verdict.decision.value == "could_not_tell", verdict
    faulted = [fault.path for fault in verdict.faults]
    assert faulted == [tmp_path / "package.json"], verdict


def test_a_failed_trust_carries_typed_fields() -> None:
    """The error says what failed, leaving the module result to the caller."""
    request = bun_trust.TrustRequest("tool", ["bun"], {}, "/global")

    with pytest.raises(bun_trust.TrustFailedError) as failure:
        bun_trust.run(request, lambda cmd, *, env, cwd: (2, "out", "err"))

    error = failure.value
    assert (error.name, error.rc, error.stdout, error.stderr, error.cmd) == (
        "tool",
        2,
        "out",
        "err",
        ["bun"],
    ), "the error lost a field"


_PINNED = '{"dependencies": {"tool": "tool@1"}}'


@pytest.mark.parametrize(
    "request_args",
    [
        {},
        {"spec": "tool@1"},
        {"trust_postinstall": True},
        {"spec": "tool@1", "trust_postinstall": True},
    ],
    ids=["plain", "spec", "trust", "spec-trust"],
)
@pytest.mark.parametrize("installed", [False, True], ids=["absent", "installed"])
@pytest.mark.parametrize(
    "text",
    ["{}", "{", '{"trustedDependencies": ["tool"]}', _PINNED],
    ids=["empty", "malformed", "trusted", "pinned"],
)
def test_a_plan_opens_the_global_manifest_once(
    tmp_path: Path, text: str, installed: bool, request_args: dict[str, object]
) -> None:
    """One plan judges one reading of the file, and none when it needs none.

    A malformed manifest fails the plan that needs it. The opening of files is
    patched to be counted; each open still reaches the real file.

    Parameters
    ----------
    tmp_path : Path
        The global directory.
    text : str
        The global manifest's text.
    installed : bool
        Whether the package is already installed.
    request_args : dict[str, object]
        The requested ``spec``, trust, both or neither.
    """
    manifest = tmp_path / "package.json"
    manifest.write_text(text)
    if installed:
        package = tmp_path / "node_modules/tool"
        package.mkdir(parents=True)
        (package / "package.json").write_text('{"version": "1.0.0"}')
    args = {
        "_ansible_check_mode": True,
        "name": "tool",
        "global_dir": str(tmp_path),
        **request_args,
    }
    needed = bool(request_args)
    outcome = (
        pytest.raises(AnsibleFailJsonError)
        if needed and text == "{"
        else contextlib.nullcontext()
    )

    with (
        mock.patch.object(bun_common, "resolve_binary", return_value="/usr/bin/bun"),
        mock.patch.object(
            pathlib.Path, "open", autospec=True, side_effect=pathlib.Path.open
        ) as opened,
        outcome,
    ):
        run_module(bun_global, args)

    reads = [call.args[0] for call in opened.call_args_list].count(manifest)
    assert reads == int(needed), opened.call_args_list
