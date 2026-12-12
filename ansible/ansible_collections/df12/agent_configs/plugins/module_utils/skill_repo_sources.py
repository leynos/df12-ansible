"""Validate source identities and selections for repository skill packs."""

from __future__ import annotations

import dataclasses
import hashlib
import re
import typing as typ
from urllib.parse import SplitResult, urlsplit, urlunsplit

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_errors as repo_errors,
)


@dataclasses.dataclass(frozen=True, slots=True)
class RepositorySpec:
    """Separate public source identity from ephemeral authenticated transport.

    Attributes
    ----------
    url : str
        Credential-free normalized identity used by caches and manifests.
    version : str
        Requested branch, tag, or complete commit identifier.
    include : tuple[str, ...] or None
        Selected pack names, or all packs when omitted.
    refresh : str
        Always-refresh or missing-ref-only policy.
    transport_url : str or None
        In-memory transport preserving userinfo and the repository path. It is
        excluded from representations and equality; omitted values use ``url``.
    """

    url: str
    version: str
    include: tuple[str, ...] | None
    refresh: str
    transport_url: str | None = dataclasses.field(
        default=None, repr=False, compare=False
    )

    @property
    def transport(self) -> str:
        """Resolve the ephemeral transport without changing public identity.

        Returns
        -------
        str
            Supplied transport URL, or the public URL for direct specifications.
        """
        return self.transport_url or self.url

    @property
    def slug(self) -> str:
        """A basename qualified by a hash of the complete source identity.

        Returns
        -------
        str
            Stable collision-resistant cache directory name.
        """
        basename = self.url.rsplit("/", 1)[-1]
        basename = re.sub(r"[^a-zA-Z0-9_-]+", "-", basename).strip("-") or "repo"
        digest = hashlib.sha256(self.url.encode()).hexdigest()[:12]
        return f"{basename[:80]}-{digest}"

    @property
    def ref(self) -> str:
        """The isolated cache ref for this requested version.

        Returns
        -------
        str
            Private Git ref with a fixed-length encoding of the version.
        """
        return "refs/agent-skills/" + hashlib.sha256(self.version.encode()).hexdigest()


def normalize_repository_url(url: str) -> str:
    """Normalize a source URL without retaining credential userinfo.

    Parameters
    ----------
    url
        URL using HTTP, HTTPS, SSH, or file transport.

    Returns
    -------
    str
        Credential-free identity with normalized host and scheme.

    Notes
    -----
    Validation raises ValueError through the shared rejection boundary.
        For empty, malformed, or unsupported URLs.
    """
    parsed = urlsplit(url.strip())
    if parsed.scheme.lower() not in {"http", "https", "ssh", "file"}:
        repo_errors.reject("Repository URL must use http, https, ssh, or file")
    if parsed.query or parsed.fragment:
        repo_errors.reject("Repository URL must have no query or fragment")
    if not parsed.path:
        repo_errors.reject("Repository URL must have a path and no query or fragment")
    host = _normalized_authority(parsed)
    path = parsed.path.rstrip("/").removesuffix(".git").rstrip("/")
    return urlunsplit((parsed.scheme.lower(), host, path, "", ""))


def _normalized_authority(parsed: SplitResult) -> str:
    """Validate and render the credential-free host, IPv6 brackets, and port.

    Returns
    -------
    str
        Normalized authority without credential userinfo.
    """
    if parsed.scheme != "file" and not parsed.hostname:
        repo_errors.reject("Repository URL requires a host")
    host = (parsed.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    if parsed.port:
        host += f":{parsed.port}"
    return host


def _repository_data(entry: object) -> dict:
    """Validate the entry envelope without reporting credential-bearing input.

    Returns
    -------
    dict
        Validated URL or mapping envelope.
    """
    data = {"url": entry} if isinstance(entry, str) else entry
    if not isinstance(data, dict):
        repo_errors.reject("Repository entries must be URLs or mappings")
    if set(data) - {"url", "version", "include", "refresh"}:
        repo_errors.reject(
            "Repository entries accept only url, version, include, refresh"
        )
    url = data.get("url")
    if not isinstance(url, str) or not url.strip():
        repo_errors.reject("Repository url must be a non-empty string")
    return data


def _valid_version(version: object) -> typ.TypeGuard[str]:
    """Accept non-option versions without refspec metacharacters.

    Returns
    -------
    bool
        Whether the value is a safe non-option ref selection.
    """
    if not isinstance(version, str) or not version:
        return False
    return not version.startswith("-") and not re.search(r"[\s:*?\[\\]", version)


def _parse_repository(entry: object) -> RepositorySpec:
    """Validate one structured selection independently of other sources.

    Returns
    -------
    RepositorySpec
        Normalized source identity and refresh policy.
    """
    data = _repository_data(entry)
    url = normalize_repository_url(data["url"])
    version = data.get("version", "HEAD")
    refresh = data.get("refresh", "always")
    if not _valid_version(version):
        repo_errors.reject(f"Invalid repository version for {url}")
    if not isinstance(refresh, str) or refresh not in {"always", "missing"}:
        repo_errors.reject(f"refresh must be always or missing for {url}")
    return RepositorySpec(
        url,
        version,
        _parse_includes(data.get("include"), url),
        refresh,
        urlunsplit(urlsplit(data["url"].strip())),
    )


def _parse_includes(includes: object, url: str) -> tuple[str, ...] | None:
    """Validate raw include names before freezing a source selection.

    Returns
    -------
    tuple[str, ...] or None
        Explicit selection, or none when every validated pack is selected.
    """
    if includes is None:
        return None
    if not isinstance(includes, list):
        repo_errors.reject(f"include must be a list of non-empty names for {url}")
    if any(not isinstance(name, str) or not name for name in includes):
        repo_errors.reject(f"include must be a list of non-empty names for {url}")
    return tuple(includes)


def normalize_repositories(repositories: list) -> list[RepositorySpec]:
    """Validate URL strings and structured repository selections.

    Parameters
    ----------
    repositories
        URL strings or mappings with url, version, include, and refresh.

    Returns
    -------
    list of RepositorySpec
        Unique source selections in caller order, retaining each first transport.

    Notes
    -----
    Equivalent aliases retain the first caller-supplied transport URL;
    credentials from later aliases are not merged or preferred.
    Validation raises ValueError through the shared rejection boundary.
        For invalid fields or conflicting versions of one normalized URL.
    """
    if not isinstance(repositories, list):
        repo_errors.reject("repositories must be a list")
    seen = {}
    for entry in repositories:
        spec = _parse_repository(entry)
        if spec.url in seen and seen[spec.url] != spec:
            repo_errors.reject(f"Conflicting selections or versions for {spec.url}")
        seen.setdefault(spec.url, spec)
    return list(seen.values())
