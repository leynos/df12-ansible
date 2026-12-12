"""Verify preserved OpenSSH policy and safe rejection of unsupported commands."""

from __future__ import annotations

import shlex
import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_repo_transport import (
    prepare_transport,
)

if typ.TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion


def _missing_config(
    _arguments: list[str],
    _environment: dict[str, str] | None,
) -> None:
    """Represent absent operator Git settings without executing a command."""


@pytest.mark.usefixtures("isolated_transport_environment")
@pytest.mark.parametrize("selection", ["GIT_SSH_COMMAND", "core.sshCommand", "GIT_SSH"])
def test_ssh_preserves_operator_identity_and_host_policy(
    monkeypatch: pytest.MonkeyPatch,
    selection: str,
    snapshot: SnapshotAssertion,
) -> None:
    """Operator OpenSSH selection survives with module bounds taking precedence."""
    settings = {
        "core.sshCommand": "ssh -i '/fixture/key with spaces' -o StrictHostKeyChecking=yes -o ConnectTimeout=900"
    }
    command = "ssh -i '/fixture/environment key' -o UserKnownHostsFile=/fixture/known"
    match selection:
        case "GIT_SSH_COMMAND":
            monkeypatch.setenv(selection, command)
            original = command
        case "GIT_SSH":
            monkeypatch.setenv(selection, "/fixture/bin/ssh")
            settings.clear()
            original = "/fixture/bin/ssh"
        case "core.sshCommand":
            original = settings["core.sshCommand"]
        case _:
            pytest.fail("The normative SSH selection must be explicitly configured")
    _, environment = prepare_transport(
        "ssh://git@example.test/source.git",
        lambda arguments, _environment: (
            settings[arguments[-1]].encode() if arguments[-1] in settings else None
        ),
    )
    arguments = shlex.split(original)
    bounded = shlex.split(environment["GIT_SSH_COMMAND"])
    normalized = [argument.replace("/fixture", "<fixture>") for argument in bounded]
    assert normalized == snapshot, "Bounded OpenSSH command rendering must stay stable"
    assert bounded[0] == arguments[0], "The selected operator executable must survive"
    assert bounded[2] == "BatchMode=yes", "OpenSSH must remain non-interactive"
    assert bounded[4] == "ConnectTimeout=30", (
        "The connection timeout must take precedence"
    )
    assert bounded[5:] == arguments[1:], (
        "Operator identity and security options must survive"
    )


@pytest.mark.usefixtures("isolated_transport_environment")
def test_password_bearing_ssh_is_rejected_without_argv_or_error_exposure() -> None:
    """SSH password userinfo is unsupported and must never reach a subprocess."""
    with pytest.raises(ValueError, match="must not contain passwords") as error:
        prepare_transport(
            "ssh://user:fake-secret@example.test/source.git", _missing_config
        )
    assert "fake-secret" not in str(error.value), (
        "SSH authentication errors must remain redacted"
    )


@pytest.mark.usefixtures("isolated_transport_environment")
@pytest.mark.parametrize(
    "command",
    [
        'ssh -i "$HOME/secret-key"',
        "ssh -i key && secret-command",
        "ssh -o ProxyCommand=$(secret-command)",
        "ssh -i `secret-command`",
        "ssh -i ~/secret-key",
        "ssh -i /fixture/secret-*",
        "ssh -i key > secret-output",
        'ssh -i "\\$secret-key"',
        "ssh -i key\\\nsecret-command",
    ],
)
def test_ssh_shell_semantics_are_rejected_instead_of_rewritten(
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    """Shell expansion and execution policies cannot safely become literal argv."""
    monkeypatch.setenv("GIT_SSH_COMMAND", command)
    with pytest.raises(
        ValueError, match="configure literal OpenSSH arguments"
    ) as error:
        prepare_transport("ssh://git@example.test/source.git", _missing_config)
    assert "secret" not in str(error.value), (
        "Unsupported policy errors must not expose policy contents"
    )


@pytest.mark.usefixtures("isolated_transport_environment")
@pytest.mark.parametrize(
    "command",
    [
        "ssh -i '/fixture/$literal key' -o 'ProxyCommand=ssh -W %h:%p bastion' -o 'UserKnownHostsFile=/fixture/known hosts'",
        'ssh -i "/fixture/key space" -o "ProxyCommand=ssh -W %h:%p bastion"',
        "ssh -i '/fixture/key;|literal' -o StrictHostKeyChecking=yes",
        r"ssh -i /fixture/key\ space -o StrictHostKeyChecking=yes",
    ],
)
def test_ssh_quoted_literal_paths_and_proxy_options_survive(
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    """Literal quoting protects identity paths and nested OpenSSH proxy arguments."""
    monkeypatch.setenv("GIT_SSH_COMMAND", command)
    _, environment = prepare_transport(
        "ssh://git@example.test/source.git", _missing_config
    )
    assert (
        shlex.split(environment["GIT_SSH_COMMAND"])[5:] == shlex.split(command)[1:]
    ), "Literal identity and proxy arguments must remain byte-exact"
