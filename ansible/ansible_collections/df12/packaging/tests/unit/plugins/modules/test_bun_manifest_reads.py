"""Call the trust decision's two readers, and its rule, directly.

Each reader answers with a value or with a state, never with an exception, and
the rule alone says what a state leads to.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_common,
)
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_manifest_reads as reads,
)
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_trust_policy as policy,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_manifest_state import (
    ManifestState as State,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.test_bun_trust_manifests import (
    _spoil,
)


def _target_of(global_dir: Path) -> object:
    """Read the global manifest and take the target ``tool`` records."""
    data = bun_common.read_global_manifest(global_dir)
    return reads.recorded_target(data, str(global_dir), "tool")


def _state_of(found: object) -> object:
    """Return a failed read's state, and anything else as it is."""
    return found.state if isinstance(found, policy.Unread) else found


def _unread(state: policy.ManifestState) -> policy.Unread:
    """Return a failed read in ``state``."""
    return policy.Unread(state, Path("package.json"))


def _installed_manifest(global_dir: Path) -> Path:
    """Return where the installed package's manifest goes, making its parent."""
    manifest = global_dir / "node_modules/tool/package.json"
    manifest.parent.mkdir(parents=True)
    return manifest


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("missing", State.NOT_INSTALLED),
        ("malformed", State.UNCLEAR),
        ("unreadable", State.UNCLEAR),
        ("wrong-shape", State.WRONG_SHAPE),
        ("scripts-not-a-map", State.WRONG_SHAPE),
    ],
)
def test_the_installed_reader_names_its_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    expected: policy.ManifestState,
) -> None:
    """A state comes back, not an exception.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    kind : str
        How the manifest is spoilt.
    expected : policy.ManifestState
        The answer the case must give.
    """
    manifest = _installed_manifest(tmp_path)
    if kind != "missing":
        manifest.write_text("{}")
        _spoil(manifest, kind, monkeypatch)

    found = reads.read_installed_scripts(str(tmp_path), "tool")

    assert isinstance(found, policy.Unread), kind
    assert (found.state, found.path) == (expected, manifest), kind


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, State.NOT_INSTALLED),
        ("{", State.UNCLEAR),
        ("[]", State.WRONG_SHAPE),
        ('{"dependencies": []}', State.WRONG_SHAPE),
        ('{"dependencies": {"tool": 1}}', State.WRONG_SHAPE),
        ("{}", None),
        ('{"dependencies": {"tool": "^1.0.0"}}', "^1.0.0"),
    ],
)
def test_the_target_reader_names_its_failure(
    tmp_path: Path, text: str | None, expected: object
) -> None:
    """The global manifest is read in the same way.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    text : str | None
        The global manifest's text, or ``None`` for no file.
    expected : object
        The answer the case must give.
    """
    if text is not None:
        (tmp_path / "package.json").write_text(text)

    found = _target_of(tmp_path)

    assert _state_of(found) == expected, text


def test_an_unreadable_global_manifest_is_unclear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refusal to open it is a state too.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    monkeypatch : pytest.MonkeyPatch
        Replaces the commands or calls the case intercepts.
    """
    manifest = tmp_path / "package.json"
    manifest.write_text(json.dumps({}))
    _spoil(manifest, "unreadable", monkeypatch)

    found = _target_of(tmp_path)

    assert _state_of(found) is State.UNCLEAR, "not reported as unclear"


_IDLE = policy.InstalledScripts({}, has_binding_gyp=False)
_PREPARING = policy.InstalledScripts({"prepare": "true"}, has_binding_gyp=False)


@pytest.mark.parametrize(
    ("installed", "target", "expected"),
    [
        *((_unread(state), policy.GitOrigin.NO, True) for state in State),
        (_IDLE, _unread(State.UNCLEAR), True),
        # A manifest that holds no target is judged on the scripts.
        (_IDLE, _unread(State.NOT_INSTALLED), False),
        (_IDLE, _unread(State.WRONG_SHAPE), False),
        (_PREPARING, _unread(State.NOT_INSTALLED), True),
        (_PREPARING, _unread(State.WRONG_SHAPE), True),
        (_PREPARING, policy.GitOrigin.NO, False),
    ],
)
def test_the_rule_for_what_cannot_be_told(
    installed: policy.InstalledScripts | policy.Unread,
    target: str | policy.GitOrigin | policy.Unread,
    expected: bool,
) -> None:
    """Unclear means ask for trust.

    Parameters
    ----------
    installed : policy.InstalledScripts | policy.Unread
        What the installed package declares, or why that cannot be told.
    target : policy.GitOrigin | policy.Unread
        The origin, or the global manifest's state for the adapter to judge.
    expected : bool
        The answer the case must give.
    """
    origin = (
        target if isinstance(target, policy.GitOrigin) else reads.git_origin(target)
    )
    asks = policy.decide_trust(installed, origin).asks_for_trust

    assert asks is expected, (installed, target)
