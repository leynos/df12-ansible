"""Verify credential isolation and bounded cache fetch and planning transports."""

from __future__ import annotations

import base64
import shlex
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_cache import (
    resolve_repository,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_sources import (
    RepositorySpec,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_transport import (
    prepare_transport,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    GitModule,
    upstream,
)

if typ.TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion


def _missing_config(
    _arguments: list[str],
    _environment: dict[str, str] | None,
) -> None:
    """Represent absent operator Git settings without executing a command."""


def _config_pairs(environment: dict[str, str]) -> list[tuple[str, str]]:
    """Decode Git's indexed child-only runtime configuration."""
    return [
        (
            environment[f"GIT_CONFIG_KEY_{index}"],
            environment[f"GIT_CONFIG_VALUE_{index}"],
        )
        for index in range(int(environment["GIT_CONFIG_COUNT"]))
    ]


@pytest.mark.usefixtures("isolated_transport_environment")
@pytest.mark.parametrize(
    ("url", "safe", "credentials"),
    [
        (
            "HTTPS://user%40team:p%3Ass%2Bword@EXAMPLE.test:8443/team/source.git/",
            "HTTPS://EXAMPLE.test:8443/team/source.git/",
            "user@team:p:ss+word",
        ),
        (
            "http://user:secret@[2001:db8::1]:8080/team/source.git?view=1#fragment",
            "http://[2001:db8::1]:8080/team/source.git?view=1#fragment",
            "user:secret",
        ),
        (
            "https://user:@example.test/source.git",
            "https://example.test/source.git",
            "user:",
        ),
        (
            "https://:secret@example.test/source.git",
            "https://example.test/source.git",
            ":secret",
        ),
    ],
    ids=["encoded-userinfo", "ipv6-uri", "empty-password", "empty-username"],
)
def test_http_userinfo_is_decoded_only_into_child_authentication(
    url: str,
    safe: str,
    credentials: str,
    snapshot: SnapshotAssertion,
) -> None:
    """Transport strips only userinfo while preserving every other URI component."""
    argument, environment = prepare_transport(url, _missing_config)
    assert argument == safe, "Original transport URI components must be retained"
    encoded = base64.b64encode(credentials.encode()).decode()
    pairs = _config_pairs(environment)
    normalized = [
        (key.replace(safe, "<repository-url>"), value) for key, value in pairs
    ]
    assert normalized == snapshot, (
        "Scoped authentication configuration must stay stable"
    )
    assert not pairs[0][1], "A scoped reset must replace inherited authentication"
    assert pairs[-1][0] == f"http.{safe}.extraHeader", (
        "Authentication must use the safe URL scope"
    )
    assert pairs[-1][1] == f"Authorization: Basic {encoded}", (
        "Decoded credential octets must form Basic authentication"
    )


@pytest.mark.usefixtures("isolated_transport_environment")
@pytest.mark.parametrize(
    "entry", ["https://example.test/team/source.git", "file:///fixture/source.git"]
)
def test_credential_free_transports_do_not_add_authentication(entry: str) -> None:
    """Public and local sources retain their argument without authentication config."""
    argument, environment = prepare_transport(entry, _missing_config)
    assert argument == entry, "Credential-free transports must remain unchanged"
    assert "GIT_CONFIG_COUNT" not in environment, (
        "No authentication configuration is needed"
    )


@pytest.mark.usefixtures("isolated_transport_environment")
@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize(
    "transport",
    [
        "https://example.test/source.git",
        "ssh://git@example.test/team/source.git",
        "git@example.test:team/source.git",
    ],
)
def test_remote_operations_forward_network_bounds_without_changing_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check_mode: bool, transport: str
) -> None:
    """Actual cache fetch and check-mode ls-remote receive the shared transport policy."""
    local = upstream(tmp_path / "source")
    module = GitModule(check_mode=check_mode)
    runner = module.run_command
    remote_calls = []

    def local_transport(arguments: list[str], **options: object) -> tuple:
        """Redirect the remote operation to Git's deterministic local transport."""
        if "fetch" in arguments or "ls-remote" in arguments:
            assert transport in arguments, "Remote source semantics must be preserved"
            environment = options["environ_update"]
            assert isinstance(environment, dict), (
                "Remote policy must use child environment overrides"
            )
            assert environment["GIT_TERMINAL_PROMPT"] == "0", (
                "Git prompting must be disabled"
            )
            if transport.startswith("https:"):
                assert environment["GIT_HTTP_LOW_SPEED_LIMIT"] == "1000", (
                    "HTTP low-speed threshold must be forwarded"
                )
                assert environment["GIT_HTTP_LOW_SPEED_TIME"] == "60", (
                    "HTTP low-speed duration must be forwarded"
                )
            else:
                command = shlex.split(environment["GIT_SSH_COMMAND"])
                assert command == [
                    "ssh",
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "ConnectTimeout=30",
                ], "OpenSSH connections must be bounded and non-interactive"
            remote_calls.append(arguments)
            arguments = [
                local if argument == transport else argument for argument in arguments
            ]
        return runner(arguments, **options)

    monkeypatch.setattr(module, "run_command", local_transport)
    repository = resolve_repository(
        module,
        RepositorySpec(
            "https://example.test/source", "main", None, "always", transport
        ),
        tmp_path / "cache",
        0,
    )
    assert repository.commit, (
        "The redirected actual operation must resolve a real commit"
    )
    assert len(remote_calls) == 1, "Each cold convergence requires one remote operation"
    assert (
        "ls-remote" in remote_calls[0] if check_mode else "fetch" in remote_calls[0]
    ), "The test must cover the corresponding real remote boundary"
    if check_mode:
        assert not (tmp_path / "cache").exists(), "Check mode must remain write-free"


@pytest.mark.usefixtures("isolated_transport_environment")
@pytest.mark.parametrize(
    "policy", ["wrapper", "variant", "invalid-command", "invalid-count", "missing-pair"]
)
def test_unsupported_transport_policy_is_rejected_without_echoing_secrets(
    monkeypatch: pytest.MonkeyPatch, policy: str
) -> None:
    """Unsafe inherited policies fail before any network operation with redacted errors."""
    match policy:
        case "wrapper":
            monkeypatch.setenv("GIT_SSH_COMMAND", "secret-wrapper --token secret")
        case "variant":
            monkeypatch.setenv("GIT_SSH_VARIANT", "secret-variant")
        case "invalid-command":
            monkeypatch.setenv("GIT_SSH_COMMAND", "ssh 'secret")
        case "invalid-count":
            monkeypatch.setenv("GIT_CONFIG_COUNT", "secret")
        case "missing-pair":
            monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
        case _:
            pytest.fail("The normative policy case must be explicitly configured")
    url = (
        "https://user:secret@example.test/source.git"
        if policy in {"invalid-count", "missing-pair"}
        else "ssh://git@example.test/source.git"
    )
    with pytest.raises(ValueError, match=r".+") as error:
        prepare_transport(url, _missing_config)
    assert "secret" not in str(error.value), (
        "Policy rejection must not expose inherited secrets"
    )


@pytest.mark.usefixtures("isolated_transport_environment")
def test_username_only_http_retains_credential_helper_lookup() -> None:
    """Removing username userinfo must not invent a password or bypass helpers."""
    safe, environment = prepare_transport(
        "https://user%40team@example.test/source.git", _missing_config
    )
    assert safe == "https://example.test/source.git", (
        "Username must leave the argument vector"
    )
    assert _config_pairs(environment) == [
        (f"credential.{safe}.username", "user@team")
    ], "Git credential helpers must still resolve the password"


@pytest.mark.usefixtures("isolated_transport_environment")
@pytest.mark.parametrize("check_mode", [False, True])
def test_failed_remote_operation_never_reports_authentication_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check_mode: bool
) -> None:
    """Remote failure discards credential-bearing stderr and reports public identity."""
    module = GitModule(check_mode=check_mode)
    runner = module.run_command
    transport = "https://user:fake-secret@example.test/source.git"

    def failed_remote(arguments: list[str], **options: object) -> tuple:
        """Inject a failed remote response without executing a network request."""
        if "fetch" in arguments or "ls-remote" in arguments:
            assert "https://example.test/source.git" in arguments, (
                "Failure argv must remain credential-free"
            )
            output = b"" if options.get("encoding") is None else ""
            return 128, output, "fake-secret user"
        return runner(arguments, **options)

    monkeypatch.setattr(module, "run_command", failed_remote)
    with pytest.raises(
        ValueError, match=r"failed for https://example\.test/source"
    ) as error:
        resolve_repository(
            module,
            RepositorySpec(
                "https://example.test/source", "main", None, "always", transport
            ),
            tmp_path / "cache",
            0,
        )
    assert "fake-secret" not in str(error.value), (
        "Remote stderr must never disclose authentication"
    )


@pytest.mark.usefixtures("isolated_transport_environment")
def test_empty_runtime_count_ignores_stale_indexed_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Git's documented empty count means zero and ignores stale config fields."""
    monkeypatch.setenv("GIT_CONFIG_COUNT", "")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "stale.secret")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "fake-secret")
    _, environment = prepare_transport(
        "https://user:secret@example.test/source.git", _missing_config
    )
    assert environment["GIT_CONFIG_COUNT"] == "2", (
        "Authentication must append after zero effective inherited entries"
    )
    assert all(
        key != "stale.secret" and value != "fake-secret"
        for key, value in _config_pairs(environment)
    ), "Ignored stale entries must not become effective configuration"


@pytest.mark.usefixtures("isolated_transport_environment")
def test_basic_authentication_preserves_opaque_percent_encoded_octets() -> None:
    """Basic authentication must not replace non-UTF8 credential octets."""
    safe, environment = prepare_transport(
        "https://user%FF:opaque%FF%00@example.test/source.git", _missing_config
    )
    encoded = base64.b64encode(b"user\xff:opaque\xff\x00").decode("ascii")
    assert _config_pairs(environment)[-1] == (
        f"http.{safe}.extraHeader",
        f"Authorization: Basic {encoded}",
    ), "Percent-encoded username and password bytes must survive exactly"
