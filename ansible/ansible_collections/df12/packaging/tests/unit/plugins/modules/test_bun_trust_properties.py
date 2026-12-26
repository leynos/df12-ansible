"""Generate the script selection invariants of ``bun_trust``.

A script that is empty or not a string is none, whatever the package's origin.
The cases that start from a recorded target are with the adapter that reads it,
in ``test_bun_git_origin``.
"""

from __future__ import annotations

import json
import typing as typ

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_trust,
    bun_trust_policy,
)
from hypothesis import given
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from pathlib import Path

_SCRIPT_NAMES = (
    *("preinstall", "install", "postinstall"),
    *("preprepare", "prepare", "postprepare", "test"),
)
_NOT_A_SCRIPT = st.one_of(
    st.just(""),
    st.none(),
    st.booleans(),
    st.integers(),
    st.lists(st.text(max_size=3), max_size=2),
    st.dictionaries(st.text(max_size=3), st.text(max_size=3), max_size=2),
)


@given(
    origin=st.sampled_from(bun_trust_policy.GitOrigin),
    scripts=st.dictionaries(st.sampled_from(_SCRIPT_NAMES), _NOT_A_SCRIPT),
)
def test_empty_or_non_string_scripts_never_ask_for_trust(
    origin: bun_trust_policy.GitOrigin, scripts: dict[str, object]
) -> None:
    """Bun takes neither for a script.

    Parameters
    ----------
    origin : bun_trust_policy.GitOrigin
        Whether the package may have come from git.
    scripts : dict[str, object]
        A generated ``scripts`` map.
    """
    assert not bun_trust_policy.has_something_to_run(
        origin, scripts, has_binding_gyp=False
    ), f"{scripts!r} has no script"


@pytest.mark.parametrize(
    ("target", "expected"), [("github:org/tool", True), ("^1.0.0", False)]
)
def test_the_decision_through_the_files_is_the_same(
    tmp_path: Path, target: str, expected: bool
) -> None:
    """The recorded target and the script map are read from where Bun puts them.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    target : str
        The target recorded in the global manifest.
    expected : bool
        The answer the case must give.
    """
    package = tmp_path / "node_modules/tool"
    package.mkdir(parents=True)
    (package / "package.json").write_text(json.dumps({"scripts": {"prepare": "true"}}))
    (tmp_path / "package.json").write_text(
        json.dumps({"dependencies": {"tool": target}})
    )

    assert (
        bun_trust.decide(str(tmp_path), "tool").decision.asks_for_trust is expected
    ), target
