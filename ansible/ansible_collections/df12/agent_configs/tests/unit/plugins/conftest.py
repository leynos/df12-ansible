"""Isolate managed-user paths for repository skill-pack unit tests.

Repository-pack tests use the ``test_skill_`` or ``test_agent_skill_repos_``
filename families. This shared boundary covers cache, discovery, publication,
rollback, ownership, adapters and process-lock tests; future repository tests
should retain those prefixes to receive the same isolation.
"""

import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolate_repository_skill_home(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep canonical destination locks inside each repository test's private home.

    Parameters
    ----------
    request : pytest.FixtureRequest
        Test identity used to select the repository-pack test families.
    tmp_path : pathlib.Path
        Per-test temporary directory containing the disposable managed home.
    monkeypatch : pytest.MonkeyPatch
        Environment isolation automatically restored after the test.

    Notes
    -----
    Publication locks deliberately ignore custom repository-cache paths. Tests
    therefore need a private managed home even when every supplied path is
    temporary. A test can override HOME after this autouse fixture runs.
    """
    if request.path.stem.startswith(("test_skill_", "test_agent_skill_repos_")):
        home = tmp_path / "managed-home"
        home.mkdir(mode=0o700)
        monkeypatch.setenv("HOME", str(home))


@pytest.fixture
def isolated_transport_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove host Git overrides before installing explicit transport policies.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Environment isolation automatically restored after the test.

    Notes
    -----
    Transport tests explicitly request this fixture. It is not autouse and does
    not change unrelated repository fixture or execution environments.
    """
    for name in tuple(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
