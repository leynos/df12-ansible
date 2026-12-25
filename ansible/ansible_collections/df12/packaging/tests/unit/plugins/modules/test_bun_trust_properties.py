"""Generate the script selection invariants of ``bun_trust``.

Whether a recorded target counts as a git resolution shows in the decision for a
package that declares only a ``prepare`` script. The prefixes are written out
here, after Bun 1.4.3's ``dependency.rs``, so that the expected answer never
comes from the code under test.
"""

from __future__ import annotations

import json
import string
import typing as typ

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import bun_trust
from hypothesis import assume, given
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from pathlib import Path

_GIT_PREFIXES = (
    "git://",
    "git+file:",
    "git+http://",
    "git+https://",
    "git+ssh:",
)
# Bun reads these as git, unless the target ends as a tarball does.
_HOST_SHORTCUTS = ("bitbucket:", "gist:", "github:", "gitlab:", "sourcehut:")
_OTHER_PREFIXES = (
    *("file:", "link:", "workspace:", "./", "../", "/", "~/", "~"),
    *("=", "<", ">", "^", "*", "|"),
    *string.digits,
)
_TARBALL_SUFFIXES = (".tar", ".tar.gz", ".tgz", ".TGZ")
# Each host's repository address, and one that it serves as an archive.
_HOST_FORMS = (
    ("gitlab.com/{}", "gitlab.com/{}/-/archive/main/x.tar.gz"),
    ("gitlab.com/{}.git", "gitlab.com/{}/repository/archive.tar.gz"),
    ("github.com/{}", "github.com/{}/releases/latest"),
    ("www.github.com/{}/tree/main", "www.github.com/{}/archive/main.tar.gz"),
    ("bitbucket.org/{}/src/main", "bitbucket.org/{}/get/main.tar.gz"),
    ("gist.github.com/{}", "gist.github.com/{}/raw/x.tar.gz"),
    ("git.sr.ht/~{}", "git.sr.ht/~{}/archive/v1.tar.gz"),
)
_SCRIPT_NAMES = (
    *("preinstall", "install", "postinstall"),
    *("preprepare", "prepare", "postprepare", "test"),
)

_TEXT = st.text(alphabet="abcXYZ019-_./#@:", max_size=20)
# Arbitrary text, half of it ending as a tarball does.
_REST = st.one_of(
    _TEXT, st.tuples(_TEXT, st.sampled_from(_TARBALL_SUFFIXES)).map("".join)
)
_NAME = st.from_regex(r"[a-z][a-z0-9-]{0,8}", fullmatch=True)
_SCHEME = st.sampled_from(["http", "https"])
_REPOSITORY = st.tuples(_NAME, _NAME).map("/".join)
_NOT_A_SCRIPT = st.one_of(
    st.just(""),
    st.none(),
    st.booleans(),
    st.integers(),
    st.lists(st.text(max_size=3), max_size=2),
    st.dictionaries(st.text(max_size=3), st.text(max_size=3), max_size=2),
)


def _counts_as_git(target: str) -> bool:
    """Return whether a ``prepare`` script alone asks for trust."""
    return bun_trust.has_something_to_run(
        target, {"prepare": "true"}, has_binding_gyp=False
    )


@given(prefix=st.sampled_from(_GIT_PREFIXES), rest=_TEXT)
def test_any_git_prefix_is_git(prefix: str, rest: str) -> None:
    """The prefix settles it, whatever follows.

    Parameters
    ----------
    prefix : str
        The start of the generated target.
    rest : str
        The generated remainder of the target.
    """
    assert _counts_as_git(prefix + rest), f"{prefix + rest!r} is git"


@given(prefix=st.sampled_from(_HOST_SHORTCUTS), rest=_REST)
def test_a_host_shortcut_is_git_unless_it_ends_as_a_tarball(
    prefix: str, rest: str
) -> None:
    """A hosted shorthand names a repository.

    Parameters
    ----------
    prefix : str
        The start of the generated target.
    rest : str
        The generated remainder of the target.
    """
    target = prefix + rest
    # ``github:owner/repo`` is git whatever the repository is called.
    assume(not (prefix == "github:" and "/" in rest))

    assert _counts_as_git(target) is (not target.lower().endswith(_TARBALL_SUFFIXES)), (
        target
    )


@given(repository=_REPOSITORY, suffix=st.sampled_from(("", *_TARBALL_SUFFIXES)))
def test_a_github_shorthand_is_git_whatever_its_name(
    repository: str, suffix: str
) -> None:
    """An owner and a repository are enough.

    Parameters
    ----------
    repository : str
        A generated ``owner/repository``.
    suffix : str
        A tarball suffix, or none.
    """
    assert _counts_as_git(f"github:{repository}{suffix}"), repository


@given(rest=st.text(alphabet="abcxyz019-.", min_size=3, max_size=12))
def test_a_longer_name_starting_ssh_is_git(rest: str) -> None:
    """Bun tries it as a repository.

    Parameters
    ----------
    rest : str
        The generated remainder of the target.
    """
    assert _counts_as_git(f"ssh{rest}"), rest


@given(prefix=st.sampled_from(_OTHER_PREFIXES), rest=_TEXT)
def test_any_other_source_prefix_is_not_git(prefix: str, rest: str) -> None:
    """A range, a version or a local path is not built from source.

    Parameters
    ----------
    prefix : str
        The start of the generated target.
    rest : str
        The generated remainder of the target.
    """
    assert not _counts_as_git(prefix + rest), f"{prefix + rest!r} is not git"


@given(
    stem=st.one_of(_TEXT, _TEXT.map("ssh".__add__)),
    suffix=st.sampled_from(_TARBALL_SUFFIXES),
)
def test_a_tarball_without_a_git_prefix_is_not_git(stem: str, suffix: str) -> None:
    """A tarball is unpacked, unless Bun takes its name for ``ssh``.

    Parameters
    ----------
    stem : str
        The generated name before the suffix.
    suffix : str
        A tarball suffix, or none.
    """
    target = stem + suffix
    # URLs, shortcuts and aliases have rules of their own.
    assume(not target.startswith((*_GIT_PREFIXES, *_HOST_SHORTCUTS)))
    assume(not target.startswith(("http://", "https://", "npm:", "ssh:")))

    taken_for_ssh = target.startswith("ssh") and len(target) > len("ssh:x")
    assert _counts_as_git(target) is taken_for_ssh, target


@given(
    scheme=_SCHEME,
    repository=_REPOSITORY,
    tail=st.sampled_from(["", ".git", "/tree/main", "#v1"]),
)
def test_a_github_url_is_git(scheme: str, repository: str, tail: str) -> None:
    """A repository URL resolves from git.

    Parameters
    ----------
    scheme : str
        ``http`` or ``https``.
    repository : str
        A generated ``owner/repository``.
    tail : str
        What follows the repository in the URL.
    """
    target = f"{scheme}://github.com/{repository}{tail}"

    assert _counts_as_git(target), f"{target!r} is git"


@given(
    scheme=_SCHEME,
    repository=_REPOSITORY,
    ref=_NAME,
    suffix=st.sampled_from(_TARBALL_SUFFIXES),
)
def test_a_github_tarball_path_is_not_git(
    scheme: str, repository: str, ref: str, suffix: str
) -> None:
    """GitHub's two tarball forms are unpacked, not built.

    Parameters
    ----------
    scheme : str
        ``http`` or ``https``.
    repository : str
        A generated ``owner/repository``.
    ref : str
        A generated Git reference.
    suffix : str
        A tarball suffix, or none.
    """
    base = f"{scheme}://github.com/{repository}"

    for target in (f"{base}/tarball/{ref}", f"{base}/archive/{ref}{suffix}"):
        assert not _counts_as_git(target), f"{target!r} is a tarball"


@given(scheme=_SCHEME, repository=_REPOSITORY, forms=st.sampled_from(_HOST_FORMS))
def test_each_host_tells_a_repository_from_an_archive(
    scheme: str, repository: str, forms: tuple[str, str]
) -> None:
    """The path, not the suffix alone, says what the address is.

    Parameters
    ----------
    scheme : str
        ``http`` or ``https``.
    repository : str
        A generated ``owner/repository``.
    forms : tuple[str, str]
        A host's repository address and its archive address.
    """
    cloned, unpacked = (f"{scheme}://{form.format(repository)}" for form in forms)

    assert _counts_as_git(cloned), f"{cloned!r} is git"
    assert not _counts_as_git(unpacked), f"{unpacked!r} is a tarball"


@given(scheme=_SCHEME, host=_NAME, path=_TEXT)
def test_any_other_host_is_not_git(scheme: str, host: str, path: str) -> None:
    """An ordinary web address is a tarball.

    Parameters
    ----------
    scheme : str
        ``http`` or ``https``.
    host : str
        A generated host name.
    path : str
        The planted path.
    """
    target = f"{scheme}://{host}.example/{path}"

    assert not _counts_as_git(target), f"{target!r} is a tarball"


@given(
    target=st.sampled_from(["^1.0.0", "1.0.0", "github:org/tool", "git+ssh://h/r"]),
    scripts=st.dictionaries(st.sampled_from(_SCRIPT_NAMES), _NOT_A_SCRIPT),
)
def test_empty_or_non_string_scripts_never_ask_for_trust(
    target: str, scripts: dict[str, object]
) -> None:
    """Bun takes neither for a script.

    Parameters
    ----------
    target : str
        The target recorded in the global manifest.
    scripts : dict[str, object]
        A generated ``scripts`` map.
    """
    assert not bun_trust.has_something_to_run(target, scripts, has_binding_gyp=False), (
        f"{scripts!r} has no script"
    )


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
