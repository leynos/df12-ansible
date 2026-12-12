"""Verify native Git URL matching preserves ordered operator HTTP headers."""

from __future__ import annotations

import os
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_cache import (
    resolve_repository,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_sources import (
    RepositorySpec,
    normalize_repositories,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_transport import (
    prepare_transport,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    GitModule,
    git,
    upstream,
)

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_transport import (
        ConfigReader,
    )
    from syrupy.assertion import SnapshotAssertion


@pytest.fixture
def native_config_reader() -> ConfigReader:
    """Provide native read-only Git queries with inherited transport policy intact.

    Returns
    -------
    ConfigReader
        Callback evaluating config arguments and optional private environment.
    """
    module = GitModule()

    def read_config(
        arguments: list[str], environment: dict[str, str] | None
    ) -> bytes | None:
        """Evaluate native configuration without filesystem or network writes.

        Returns
        -------
        bytes or None
            Native query output, or None when no setting matches.
        """
        updates = {
            key: value
            for key, value in os.environ.items()
            if key.startswith("GIT_CONFIG_")
        }
        updates.update(environment or {})
        status, output, _ = module.run_command(
            [module.get_bin_path("git"), "config", *arguments],
            environ_update=updates,
            encoding=None,
        )
        return output if status == 0 else None

    return read_config


def _install_runtime_config(
    monkeypatch: pytest.MonkeyPatch, pairs: list[tuple[str, str]]
) -> None:
    """Install ordered native Git runtime settings for one operator-policy case."""
    monkeypatch.setenv("GIT_CONFIG_COUNT", str(len(pairs)))
    for index, (key, value) in enumerate(pairs):
        monkeypatch.setenv(f"GIT_CONFIG_KEY_{index}", key)
        monkeypatch.setenv(f"GIT_CONFIG_VALUE_{index}", value)


def _config_pairs(environment: dict[str, str]) -> list[tuple[str, str]]:
    """Decode ordered child-only configuration for the native Git oracle."""
    return [
        (
            environment[f"GIT_CONFIG_KEY_{index}"],
            environment[f"GIT_CONFIG_VALUE_{index}"],
        )
        for index in range(int(environment["GIT_CONFIG_COUNT"]))
    ]


@pytest.mark.usefixtures("isolated_transport_environment")
@pytest.mark.parametrize("reset_headers", [False, True])
def test_inherited_runtime_configuration_is_preserved_and_auth_is_url_scoped(
    monkeypatch: pytest.MonkeyPatch,
    reset_headers: bool,
    native_config_reader: ConfigReader,
    snapshot: SnapshotAssertion,
) -> None:
    """Git retains tenant/SSL policy while replacing only selected authentication."""
    safe = "https://example.test/team/source.git"
    inherited = [
        ("http.sslVerify", "true"),
        (f"http.{safe}.extraHeader", "X-Tenant: original"),
        (f"http.{safe}.extraHeader", "aUtHoRiZaTiOn: inherited"),
    ]
    if reset_headers:
        inherited.extend([
            (f"http.{safe}.extraHeader", ""),
            (f"http.{safe}.extraHeader", "X-Tenant: selected"),
        ])
    expected_tenant = "X-Tenant: selected" if reset_headers else "X-Tenant: original"
    _install_runtime_config(monkeypatch, inherited)
    module = GitModule()

    _, environment = prepare_transport(
        "https://user:secret@example.test/team/source.git", native_config_reader
    )
    pairs = _config_pairs(environment)
    assert pairs[: len(inherited)] == inherited, (
        "Existing indexed runtime entries must survive"
    )
    appended = pairs[len(inherited) :]
    normalized = [
        (key.replace(safe, "<repository-url>"), value) for key, value in appended
    ]
    assert normalized == snapshot, (
        "Scoped tenant and authentication configuration must stay stable"
    )
    assert not appended[0][1], "A scoped reset must replace inherited authentication"
    assert appended[1][1] == expected_tenant, (
        "The effective operator tenant header must survive"
    )
    assert appended[-1][1] == "Authorization: Basic dXNlcjpzZWNyZXQ=", (
        "The new authentication must replace stale Authorization"
    )
    assert all(key == f"http.{safe}.extraHeader" for key, _ in appended), (
        "Every replacement header must retain the selected URL scope"
    )
    status, value, _ = module.run_command(
        [module.get_bin_path("git"), "config", "--get", "http.sslVerify"],
        environ_update=environment,
    )
    assert status == 0 and value.strip() == "true", (
        "Git must evaluate the preserved operator policy"
    )
    status, values, _ = module.run_command(
        [
            module.get_bin_path("git"),
            "config",
            "--get-all",
            f"http.{safe}.extraHeader",
        ],
        environ_update=environment,
    )
    assert status == 0 and values.splitlines()[-3:] == [
        "",
        expected_tenant,
        "Authorization: Basic dXNlcjpzZWNyZXQ=",
    ], "Git must select the scoped reset, retained tenant, and new authentication"


@pytest.mark.usefixtures("isolated_transport_environment")
@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        (
            [
                ("http.extraHeader", "X-Global: yes"),
                ("http.https://example.test/.extraHeader", "X-Host: yes"),
                ("http.https://example.test/team/.extraHeader", "X-Team: yes"),
                (
                    "http.https://example.test/team/source.git.extraHeader",
                    "X-Repo: yes",
                ),
                ("http.extraHeader", "X-Ignored: later global"),
                ("http.https://other.test/.extraHeader", "X-Ignored: other host"),
            ],
            ["X-Global: yes", "X-Host: yes", "X-Team: yes", "X-Repo: yes"],
        ),
        (
            [
                (
                    "http.https://example.test/team/source.git.extraHeader",
                    "X-Repo: first",
                ),
                ("http.https://example.test/.extraHeader", "X-Ignored: broader"),
                (
                    "http.https://example.test/team/source.git.extraHeader",
                    "X-Repo: second",
                ),
            ],
            ["X-Repo: first", "X-Repo: second"],
        ),
        (
            [
                ("http.extraHeader", "X-Ignored: cleared"),
                ("http.https://example.test/.extraHeader", ""),
                ("http.https://example.test/.extraHeader", "X-Host: surviving"),
                (
                    "http.https://example.test/team/source.git.extraHeader",
                    "AUTHORIZATION: stale",
                ),
                (
                    "http.https://example.test/team/source.git.extraHeader",
                    "X-Repo: surviving",
                ),
            ],
            ["X-Host: surviving", "X-Repo: surviving"],
        ),
        (
            [
                ("http.extraHeader", "X-Global: surviving"),
                ("http.https://example.test/teams/.extraHeader", "X-Ignored: sibling"),
                (
                    "http.https://example.test/team/source.extraHeader",
                    "X-Ignored: partial component",
                ),
                (
                    "http.https://example.test:8443/.extraHeader",
                    "X-Ignored: different port",
                ),
            ],
            ["X-Global: surviving"],
        ),
    ],
    ids=[
        "increasing-specificity",
        "later-worse-match",
        "accepted-reset",
        "unmatched-scopes",
    ],
)
def test_native_http_matcher_preserves_order_and_scope(
    monkeypatch: pytest.MonkeyPatch,
    headers: list[tuple[str, str]],
    expected: list[str],
    native_config_reader: ConfigReader,
) -> None:
    """Git's ordered non-worse URL matches define the effective HTTP header list."""
    _install_runtime_config(monkeypatch, headers)
    module = GitModule()

    safe, environment = prepare_transport(
        "https://user:secret@example.test/team/source.git", native_config_reader
    )
    appended = _config_pairs(environment)[len(headers) :]
    assert appended == [
        (f"http.{safe}.extraHeader", value)
        for value in ["", *expected, "Authorization: Basic dXNlcjpzZWNyZXQ="]
    ], "Only Git-accepted non-authentication headers may survive the replacement reset"
    status, output, _ = module.run_command(
        [module.get_bin_path("git"), "config", "--get-all", f"http.{safe}.extraHeader"],
        environ_update=environment,
    )
    assert status == 0 and output.splitlines()[-len(expected) - 2 :] == [
        "",
        *expected,
        "Authorization: Basic dXNlcjpzZWNyZXQ=",
    ], "Native Git must evaluate the complete replacement header list"
    assert all(
        "agentskillsheadermatch" not in key for key, _ in _config_pairs(environment)
    ), "Private query markers must not enter the final remote environment"


@pytest.mark.usefixtures("isolated_transport_environment")
@pytest.mark.parametrize(
    "other",
    ["https://other.test/team/source.git", "https://example.test/team/other.git"],
)
def test_authenticated_header_isolated_from_other_repository_urls(
    native_config_reader: ConfigReader,
    other: str,
) -> None:
    """Host and repository-path boundaries prevent credential header selection."""
    _, environment = prepare_transport(
        "https://user:secret@example.test/team/source.git", native_config_reader
    )
    output = native_config_reader(
        ["--get-urlmatch", "http.extraHeader", other], environment
    )
    assert output is None, (
        "Other hosts and sibling repository paths must receive no credentials"
    )


def _assert_credential_free_repository(cache: Path) -> None:
    """Verify metadata and every bare-cache file omit fixture credentials."""
    assert not (cache / "FETCH_HEAD").exists(), (
        "Credentialed fetching should not persist FETCH_HEAD."
    )
    assert not list((cache / "logs").rglob("*")), (
        "Credentialed fetching should not write reflog entries."
    )
    for path in cache.rglob("*"):
        if path.is_file():
            assert b"transport-secret" not in path.read_bytes(), (
                "No cache file should persist the transport password."
            )
            assert b"fixture-user" not in path.read_bytes(), (
                "No cache file should persist the transport username."
            )


@pytest.fixture
def authenticated_repository_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check_mode: bool
) -> tuple[GitModule, RepositorySpec, Path]:
    """Provide authenticated Git redirected to a local fixture with boundary checks.

    Parameters
    ----------
    tmp_path
        Per-test repository and cache root.
    monkeypatch
        Isolated command-runner replacement.
    check_mode
        Parametrized operation selecting fetch or remote planning.

    Returns
    -------
    tuple[GitModule, RepositorySpec, Path]
        Real-Git module, authenticated selection, and private cache path.
    """
    local_url = upstream(tmp_path / "source")
    url = "https://fixture-user:transport-secret@example.test/team/source.git"
    spec = normalize_repositories([url])[0]
    module = GitModule(check_mode=check_mode)
    runner = module.run_command
    cache = tmp_path / "cache"

    def local_transport(arguments: list[str], **options: object) -> tuple:
        """Redirect authenticated network transport to a real local fixture."""
        if "fetch" in arguments or "ls-remote" in arguments:
            safe_url = "https://example.test/team/source.git"
            assert safe_url in arguments, (
                "Transport must retain the credential-free URL"
            )
            assert all(
                "fixture-user" not in value and "transport-secret" not in value
                for value in arguments
            ), "Credentials must never appear in command arguments"
            environment = options["environ_update"]
            assert isinstance(environment, dict), (
                "Remote policy must use child environment overrides"
            )
            count = int(environment["GIT_CONFIG_COUNT"])
            pairs = [
                (
                    environment[f"GIT_CONFIG_KEY_{index}"],
                    environment[f"GIT_CONFIG_VALUE_{index}"],
                )
                for index in range(count)
            ]
            assert (
                f"http.{safe_url}.extraHeader",
                "Authorization: Basic Zml4dHVyZS11c2VyOnRyYW5zcG9ydC1zZWNyZXQ=",
            ) in pairs, "Authentication must be URL-scoped in the child environment"
            arguments = [
                local_url if argument == safe_url else argument
                for argument in arguments
            ]
        result = runner(arguments, **options)
        if arguments[-3:] == ["add", "origin", spec.url]:
            # Initialization now seeds the bare repository before its final rename.
            git(Path(arguments[2]), "config", "core.logAllRefUpdates", "always")
        return result

    monkeypatch.setattr(module, "run_command", local_transport)
    return module, spec, cache


@pytest.mark.parametrize("check_mode", [False, True])
def test_credentials_are_transport_only_and_not_persisted(
    authenticated_repository_transport: tuple[GitModule, RepositorySpec, Path],
    check_mode: bool,
) -> None:
    """Only scoped child environment receives authentication credentials."""
    module, spec, cache = authenticated_repository_transport
    repository = resolve_repository(module, spec, cache, 0)
    assert "fixture-user" not in repr(spec), (
        "The repository specification representation should redact usernames."
    )
    assert "transport-secret" not in repr(spec), (
        "The repository specification representation should redact passwords."
    )
    assert repository.result()["url"] == "https://example.test/team/source", (
        "Repository results should expose only the canonical public URL."
    )
    if check_mode:
        assert not cache.exists(), (
            "Check mode should not create a credential-bearing cache."
        )
    else:
        _assert_credential_free_repository(repository.path)
