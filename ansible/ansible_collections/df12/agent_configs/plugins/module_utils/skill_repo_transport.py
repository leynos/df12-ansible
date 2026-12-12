"""Bound skill-cache remote operations without placing HTTP secrets in argv.

Only repository skill-pack cache operations use this transport policy. Runtime
Git configuration remains in the child environment, never in cache files.
"""

from __future__ import annotations

import base64
import collections.abc as cabc
import os
import re
import shlex
import typing as typ
import uuid
from pathlib import Path
from urllib.parse import unquote, unquote_to_bytes, urlsplit

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_errors as repo_errors,
)


class RepositoryModule(typ.Protocol):
    """Minimum Ansible command/check-mode interface used by repository utilities."""

    check_mode: bool

    def get_bin_path(self, name: str, /, *, required: bool = False) -> str:
        """Resolve the required Git executable.

        Parameters
        ----------
        name
            Command basename.
        required
            Whether absence is a module failure.

        Returns
        -------
        str
            Executable path.
        """
        ...

    def run_command(
        self,
        arguments: list[str],
        /,
        *,
        encoding: str | None = "utf-8",
        environ_update: dict[str, str] | None = None,
    ) -> tuple:
        """Execute a command through the managed-host module boundary.

        Parameters
        ----------
        arguments
            Argument vector.
        encoding
            Output decoding, or None to retain exact blob bytes.
        environ_update
            Environment overrides for non-interactive Git commands.

        Returns
        -------
        tuple
            Exit status, standard output, and standard error.
        """
        ...


type ConfigReader = cabc.Callable[[list[str], dict[str, str] | None], bytes | None]


def _runtime_config() -> tuple[int, dict[str, str]]:
    """Copy existing indexed runtime configuration without exposing its values.

    Returns
    -------
    tuple[int, dict[str, str]]
        Effective entry count and existing indexed environment pairs.
    """
    raw_count = os.environ.get("GIT_CONFIG_COUNT") or "0"
    if not re.fullmatch(r"[0-9]+", raw_count):
        repo_errors.reject("Invalid inherited Git runtime configuration count")
    count = int(raw_count)
    environment = {}
    for index in range(count):
        for kind in ("KEY", "VALUE"):
            name = f"GIT_CONFIG_{kind}_{index}"
            if name not in os.environ:
                repo_errors.reject("Incomplete inherited Git runtime configuration")
            environment[name] = os.environ[name]
    return count, environment


def _http_environment(
    url: str,
    username: str,
    password: str | None,
    read_config: ConfigReader,
) -> dict[str, str]:
    """Append URL-scoped authentication after clearing inherited scoped headers.

    Returns
    -------
    dict[str, str]
        Inherited runtime entries with scoped authentication appended.
    """
    count, environment = _runtime_config()
    if password is None:
        entries = [(f"credential.{url}.username", unquote(username))]
    else:
        credentials = unquote_to_bytes(username) + b":" + unquote_to_bytes(password)
        authorization = "Authorization: Basic " + base64.b64encode(credentials).decode(
            "ascii"
        )
        headers = _preserved_http_headers(read_config, url)
        entries = [
            (f"http.{url}.extraHeader", value)
            for value in ("", *headers, authorization)
        ]
    for offset, (key, value) in enumerate(entries):
        environment[f"GIT_CONFIG_KEY_{count + offset}"] = key
        environment[f"GIT_CONFIG_VALUE_{count + offset}"] = value
    environment["GIT_CONFIG_COUNT"] = str(count + len(entries))
    return environment


def _http_header_queries(
    read_config: ConfigReader,
    url: str,
) -> cabc.Iterator[tuple[bytes, list[str], dict[str, str]]]:
    """Prepare ordered header-prefix queries without changing configuration.

    Yields
    ------
    tuple[bytes, list[str], dict[str, str]]
        Original header bytes, native URL-match arguments, and private query
        environment retaining inherited runtime settings.
    """
    output = read_config(
        ["--null", "--get-regexp", r"^http\.(.*\.)?extraheader$"], None
    )
    if not output:
        return
    count, environment = _runtime_config()
    marker = "agentskillsheadermatch" + uuid.uuid4().hex
    for index, record in enumerate(output.rstrip(b"\0").split(b"\0")):
        key, separator, value = record.partition(b"\n")
        if not separator:
            repo_errors.reject("HTTP extraHeader requires a string value")
        environment[f"GIT_CONFIG_KEY_{count + index}"] = (
            key.decode().removesuffix("extraheader") + marker
        )
        environment[f"GIT_CONFIG_VALUE_{count + index}"] = str(index)
        environment["GIT_CONFIG_COUNT"] = str(count + index + 1)
        yield value, ["--get-urlmatch", f"http.{marker}", url], environment.copy()


def _matched_http_headers(read_config: ConfigReader, url: str) -> cabc.Iterator[str]:
    """Let Git select each header accepted by its ordered HTTP URL matcher.

    Yields
    ------
    str
        Headers accepted in order by Git's native HTTP URL matcher.
    """
    # HTTP accumulates every non-worse match in config order. The config CLI
    # exposes only the last such match; prefix queries recover acceptance.
    for index, (value, arguments, environment) in enumerate(
        _http_header_queries(read_config, url)
    ):
        selected = read_config(arguments, environment)
        if selected == f"{index}\n".encode("ascii"):
            yield value.decode()


def _preserved_http_headers(read_config: ConfigReader, url: str) -> list[str]:
    """Retain accepted non-authentication headers after Git's empty resets.

    Returns
    -------
    list[str]
        Effective non-Authorization headers after accepted resets.
    """
    headers = []
    for header in _matched_http_headers(read_config, url):
        if not header:
            headers.clear()
        elif header.partition(":")[0].strip().lower() != "authorization":
            headers.append(header)
    return headers


def _config_text(read_config: ConfigReader, key: str) -> str:
    """Read an optional effective Git setting without changing configuration.

    Returns
    -------
    str
        Effective configuration text, or empty text when absent.
    """
    value = read_config(["--get", key], None)
    return value.decode().strip() if value else ""


def _has_shell_syntax(command: str) -> bool:
    """Detect expansion and control syntax outside literal shell quoting.

    Returns
    -------
    bool
        Whether literal argv reconstruction would change shell semantics.
    """
    # Each state controls both forbidden syntax and how the next character is
    # interpreted. Escapes inside double quotes differ from unquoted escapes;
    # single quotes make every character except the closing quote literal.
    transitions = {
        "plain": {"\\": "escape", "'": "single", '"': "double"},
        "single": {"'": "plain"},
        "double": {"\\": "double-escape", '"': "plain"},
    }
    defaults = {
        "plain": "plain",
        "single": "single",
        "double": "double",
        "escape": "plain",
        "double-escape": "double",
    }
    forbidden = {
        "plain": ";&|<>()\n*?[]{}~#$`",
        "single": "",
        "double": "$`",
        "escape": "\n",
        "double-escape": "\n$`",
    }
    state = "plain"
    for character in command:
        if character in forbidden[state]:
            return True
        state = transitions.get(state, {}).get(character, defaults[state])
    return False


def _plain_ssh_arguments(command: str) -> list[str]:
    """Parse literal OpenSSH arguments while rejecting unsupported shell semantics.

    Returns
    -------
    list[str]
        Literal command arguments retaining operator identity and security options.
    """
    if _has_shell_syntax(command):
        repo_errors.reject(
            "SSH shell expansion or operators are unsupported; "
            "configure literal OpenSSH arguments"
        )
    try:
        return shlex.split(command)
    except ValueError:
        return repo_errors.reject(
            "Invalid SSH command; configure a plain OpenSSH command"
        )


def _operator_ssh_arguments(read_config: ConfigReader) -> list[str]:
    """Resolve operator SSH command precedence without changing literal options.

    Returns
    -------
    list[str]
        Selected shell-free OpenSSH argument vector, or an executable pathname.
    """
    command = os.environ.get("GIT_SSH_COMMAND") or _config_text(
        read_config, "core.sshCommand"
    )
    if command:
        return _plain_ssh_arguments(command)
    # GIT_SSH selects an executable pathname rather than a shell command.
    return [os.environ.get("GIT_SSH") or "ssh"]


def _ssh_environment(
    read_config: ConfigReader,
) -> dict[str, str]:
    """Preserve OpenSSH policy and reject wrappers whose options cannot be bounded.

    Returns
    -------
    dict[str, str]
        Preserved OpenSSH command with enforced connection bounds.
    """
    variant = os.environ.get("GIT_SSH_VARIANT") or _config_text(
        read_config, "ssh.variant"
    )
    if variant not in {"", "ssh", "auto"}:
        repo_errors.reject("Skill repository SSH requires the OpenSSH variant")
    arguments = _operator_ssh_arguments(read_config)
    if not arguments or Path(arguments[0]).name != "ssh":
        repo_errors.reject(
            "Skill repository SSH requires a plain OpenSSH command; "
            "custom wrappers cannot be bounded safely"
        )
    # OpenSSH takes the first value for each option, so module bounds precede
    # operator options while identity and host-key policy remain intact.
    bounded = [
        arguments[0],
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=30",
        *arguments[1:],
    ]
    return {"GIT_SSH_COMMAND": shlex.join(bounded), "GIT_SSH_VARIANT": "ssh"}


def _http_transport(url: str, read_config: ConfigReader) -> tuple[str, dict[str, str]]:
    """Separate HTTP argument identity from authenticated child configuration.

    Returns
    -------
    tuple[str, dict[str, str]]
        Userinfo-free URL and bounded HTTP child environment retaining policy.
    """
    environment = {
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_HTTP_LOW_SPEED_LIMIT": "1000",
        "GIT_HTTP_LOW_SPEED_TIME": "60",
    }
    parsed = urlsplit(url)
    if parsed.username is None:
        return url, environment
    start = url.index("://") + 3
    authority = parsed.netloc.rsplit("@", 1)[-1]
    safe = url[:start] + authority + url[start + len(parsed.netloc) :]
    environment.update(
        _http_environment(safe, parsed.username, parsed.password, read_config)
    )
    return safe, environment


def prepare_transport(
    url: str, read_config: ConfigReader
) -> tuple[str, dict[str, str]]:
    """Prepare one remote operation's safe argument and child-only environment.

    Parameters
    ----------
    url
        Original ephemeral repository transport URL, including any userinfo.
    read_config
        Read-only callback accepting Git configuration argument lists and optional
        child environment overrides, returning bytes or None when absent. Used
        for native HTTP URL matching and effective SSH command policy; never
        changes configuration.

    Returns
    -------
    tuple[str, dict[str, str]]
        URL retaining its original URI components except HTTP userinfo, and
        environment overrides containing scoped authentication and network
        bounds. Username-only HTTP URLs retain credential-helper lookup via
        scoped credential.username configuration. HTTP transfers below 1000
        bytes per second for 60 seconds abort.
        SSH connections are non-interactive with a 30-second connection timeout;
        established SSH transfers have no imposed total execution deadline.

    Raises
    ------
    ValueError
        If inherited runtime configuration is invalid or SSH policy cannot be
        preserved safely. Errors never include authentication values.

    Notes
    -----
    This helper does not expand the repository module's accepted URL formats.
    The caller must not persist or log the returned environment.
    """
    parsed = urlsplit(url)
    if parsed.scheme.lower() in {"http", "https"}:
        return _http_transport(url, read_config)
    environment = {"GIT_TERMINAL_PROMPT": "0"}
    if parsed.scheme.lower() == "ssh":
        if parsed.password is not None:
            message = "SSH repository URLs must not contain passwords"
            raise ValueError(message)
        environment.update(_ssh_environment(read_config))
        return url, environment
    if "://" not in url and re.match(r"[^/]+:", url):
        environment.update(_ssh_environment(read_config))
    return url, environment
