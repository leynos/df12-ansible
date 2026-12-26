"""Tell whether Bun resolved a recorded target from a git repository.

The rules are those of Bun 1.4.3: ``Tag::infer`` in
``src/install/dependency.rs``, and each host's ``extract`` in
``src/install/hosted_git_info.rs``. Bun runs the ``prepare`` scripts only for a
git resolution, so this settles whether they count.
"""

from __future__ import annotations

import typing as typ
import urllib.parse

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_GIT_PROTOCOLS = ("git://", "git+file:", "git+http://", "git+https://", "git+ssh:")
# Shorthands for a hosted repository; a tarball suffix overrides all but one.
_SHORTCUTS = ("bitbucket:", "gist:", "github:", "gitlab:", "sourcehut:")
# A registry range or version, or a local folder or tarball.
_OTHER_PREFIXES = ("file:", "link:", "workspace:", *"./~=<>^*|0123456789")
_TARBALL_SUFFIXES = (".tar", ".tar.gz", ".tgz")


def _is_tarball(text: str) -> bool:
    """Return whether ``text`` ends as Bun expects a tarball to.

    Parameters
    ----------
    text : str
        A recorded target or a path in one.

    Returns
    -------
    bool
        ``True`` for a tarball suffix.
    """
    return text.lower().endswith(_TARBALL_SUFFIXES)


def _is_github_shorthand(text: str) -> bool:
    """Return whether ``text`` is ``owner/repository``, with any ``#ref``.

    Parameters
    ----------
    text : str
        What follows ``github:`` or ``github.com/``.

    Returns
    -------
    bool
        ``True`` for the shorthand.
    """
    head = text.partition("#")[0]
    # An empty text has no slash, so the last line refuses it.
    if text.startswith((".", "/")) or head.count("/") > 1:
        return False
    if any(character in ":@ \t\n\r\x0b\x0c" for character in head):
        return False
    pound = text.rfind("#")
    before_ref = text if pound <= 0 else text[:pound]
    return "/" in text and not before_ref.endswith("/")


def _names_project(owner: str, project: str) -> bool:
    """Return whether both parts of a repository address are there.

    Parameters
    ----------
    owner : str
        The owner or group.
    project : str
        The project, with any ``.git``.

    Returns
    -------
    bool
        ``True`` when neither is empty.
    """
    return bool(owner and project.removesuffix(".git"))


def _owner_and_project(path: str, archive: str) -> bool:
    """Read ``owner/project``, unless the third part says it is an archive.

    Parameters
    ----------
    path : str
        The URL path, without its first slash.
    archive : str
        The part that marks an archive.

    Returns
    -------
    bool
        ``True`` for a repository.
    """
    segments = path.split("/")
    if len(segments) < len(("owner", "project")) or segments[2:3] == [archive]:
        return False
    return _names_project(segments[0], segments[1])


def _github(path: str) -> bool:
    """Take a repository's root or a ``tree`` of it, and nothing else.

    Parameters
    ----------
    path : str
        The URL path, without its first slash.

    Returns
    -------
    bool
        ``True`` for a repository.
    """
    return path.split("/")[2:3] in ([], ["tree"]) and _owner_and_project(path, "")


def _gitlab(path: str) -> bool:
    """Take any group and project, outside GitLab's archive and page paths.

    Parameters
    ----------
    path : str
        The URL path, without its first slash.

    Returns
    -------
    bool
        ``True`` for a repository.
    """
    if "/-/" in path or "/archive.tar.gz" in path:
        return False
    group, _, project = path.rpartition("/")
    return _names_project(group, project)


def _gist(path: str) -> bool:
    """Take a gist, with or without its owner, but not a raw file of it.

    Parameters
    ----------
    path : str
        The URL path, without its first slash.

    Returns
    -------
    bool
        ``True`` for a gist.
    """
    first, second, third = [*path.split("/"), "", ""][:3]
    return third != "raw" and bool((second or first).removesuffix(".git"))


_HOSTS: typ.Final[dict[str, cabc.Callable[[str], bool]]] = {
    "bitbucket.org": lambda path: _owner_and_project(path, "get"),
    "gist.github.com": _gist,
    "git.sr.ht": lambda path: _owner_and_project(path, "archive"),
    "github.com": _github,
    "gitlab.com": _gitlab,
}


def _url_may_be_git(url: str) -> bool:
    """Read an ``http`` URL, which is a tarball unless a host takes it.

    Parameters
    ----------
    url : str
        The recorded ``http`` or ``https`` target.

    Returns
    -------
    bool
        ``False`` for a tarball.
    """
    rest = url.partition("://")[2]
    if rest.startswith("github.com/"):
        path = rest.removeprefix("github.com/")
        if _is_tarball(path) or path.split("/")[2:3] == ["tarball"]:
            return False
        if _is_github_shorthand(path):
            return True
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").removeprefix("www.")
    except ValueError:
        # Not an address this can take apart, so it cannot be told.
        return True
    takes = _HOSTS.get(host)
    return takes is not None and takes(parts.path.removeprefix("/"))


def _is_git_whatever_its_name(target: str) -> bool:
    """Return whether Bun takes ``target`` for git even if it ends as a tarball.

    Parameters
    ----------
    target : str
        A shorthand or a prefixed specifier.

    Returns
    -------
    bool
        ``True`` for a git protocol, ``github:owner/repository`` and ``ssh``.
    """
    if target.startswith(_GIT_PROTOCOLS):
        return True
    if target.startswith("github:"):
        return _is_github_shorthand(target.removeprefix("github:"))
    # Bun tries any longer name that starts ``ssh`` as a repository.
    return target.startswith("ssh") and len(target) > len("ssh:x")


def _specifier_may_be_git(target: str) -> bool:
    """Read a target that is neither a URL for a host nor an alias.

    Parameters
    ----------
    target : str
        A shorthand, a prefixed specifier, a path, a version or a tag.

    Returns
    -------
    bool
        ``False`` when Bun does not take it from git.
    """
    if _is_git_whatever_its_name(target):
        return True
    if target.startswith(_SHORTCUTS):
        return not _is_tarball(target)
    if target.startswith(_OTHER_PREFIXES) or _is_tarball(target):
        return False
    # What remains is ``owner/repo``, ``user@host:path`` or a distribution tag.
    return "/" in target or ":" in target


def may_be_git(target: str | None) -> bool:
    """Return ``False`` only when Bun certainly did not resolve a git package.

    Parameters
    ----------
    target : str | None
        The target recorded in the global manifest, if any.

    Returns
    -------
    bool
        ``True`` for a git target and for one that cannot be told.

    Examples
    --------
    >>> may_be_git("https://gitlab.com/group/tool/-/archive/main/tool.tar.gz")
    False
    >>> may_be_git("gitlab:group/tool")
    True
    """
    if target is None:
        return True
    if target.startswith("npm:"):
        _, _, aliased = target.removeprefix("npm:").removeprefix("@").partition("@")
        return bool(aliased) and may_be_git(aliased)
    if target.startswith(("http://", "https://")):
        return _url_may_be_git(target)
    return _specifier_may_be_git(target)
