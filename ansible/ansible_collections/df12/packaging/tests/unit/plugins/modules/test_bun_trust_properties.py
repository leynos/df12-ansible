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
    "ssh:",
    "github:",
)
# Bun reads these as git too, unless the target ends as a tarball does.
_HOST_SHORTCUTS = ("bitbucket:", "gist:", "gitlab:", "sourcehut:")
_OTHER_PREFIXES = (
    *("file:", "link:", "workspace:", "./", "../", "/", "~/", "~"),
    *("=", "<", ">", "^", "*", "|"),
    *string.digits,
)
_TARBALL_SUFFIXES = (".tar", ".tar.gz", ".tgz", ".TGZ")
_OTHER_HOSTS = ("bitbucket.org", "gist.github.com", "git.sr.ht", "gitlab.com")
_SCRIPT_NAMES = (
    *("preinstall", "install", "postinstall"),
    *("preprepare", "prepare", "postprepare", "test"),
)

_TEXT = st.text(alphabet="abcXYZ019-_./#@:", max_size=20)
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
    """The prefix settles it, whatever follows."""
    assert _counts_as_git(prefix + rest), f"{prefix + rest!r} is git"


@given(prefix=st.sampled_from(_HOST_SHORTCUTS), rest=_TEXT)
def test_a_host_shortcut_is_git(prefix: str, rest: str) -> None:
    """A hosted shorthand names a repository."""
    assume(not rest.lower().endswith(_TARBALL_SUFFIXES))

    assert _counts_as_git(prefix + rest), f"{prefix + rest!r} is git"


@given(prefix=st.sampled_from(_OTHER_PREFIXES), rest=_TEXT)
def test_any_other_source_prefix_is_not_git(prefix: str, rest: str) -> None:
    """A range, a version or a local path is not built from source."""
    assert not _counts_as_git(prefix + rest), f"{prefix + rest!r} is not git"


@given(stem=_TEXT, suffix=st.sampled_from(_TARBALL_SUFFIXES))
def test_a_tarball_without_a_git_prefix_is_not_git(stem: str, suffix: str) -> None:
    """A tarball is unpacked, not built."""
    target = stem + suffix
    # URLs and aliases have rules of their own; Bun takes a bare ``ssh`` for git.
    assume(not target.startswith((*_GIT_PREFIXES, *_HOST_SHORTCUTS)))
    assume(not target.startswith(("http://", "https://", "npm:", "ssh")))

    assert not _counts_as_git(target), f"{target!r} is a tarball"


@given(
    scheme=_SCHEME,
    repository=_REPOSITORY,
    tail=st.sampled_from(["", ".git", "/tree/main", "#v1"]),
)
def test_a_github_url_is_git(scheme: str, repository: str, tail: str) -> None:
    """A repository URL resolves from git."""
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
    """GitHub's two tarball forms are unpacked, not built."""
    base = f"{scheme}://github.com/{repository}"

    for target in (f"{base}/tarball/{ref}", f"{base}/archive/{ref}{suffix}"):
        assert not _counts_as_git(target), f"{target!r} is a tarball"


@given(scheme=_SCHEME, host=st.sampled_from(_OTHER_HOSTS), path=_TEXT)
def test_another_git_host_may_be_git(scheme: str, host: str, path: str) -> None:
    """Their URLs cannot be told apart here, so trust is kept."""
    target = f"{scheme}://{host}/{path}"

    assert _counts_as_git(target), f"{target!r} may be git"


@given(scheme=_SCHEME, host=_NAME, path=_TEXT)
def test_any_other_host_is_not_git(scheme: str, host: str, path: str) -> None:
    """An ordinary web address is a tarball."""
    target = f"{scheme}://{host}.example/{path}"

    assert not _counts_as_git(target), f"{target!r} is a tarball"


@given(
    target=st.sampled_from(["^1.0.0", "1.0.0", "github:org/tool", "git+ssh://h/r"]),
    scripts=st.dictionaries(st.sampled_from(_SCRIPT_NAMES), _NOT_A_SCRIPT),
)
def test_empty_or_non_string_scripts_never_ask_for_trust(
    target: str, scripts: dict[str, object]
) -> None:
    """Bun takes neither for a script."""
    assert not bun_trust.has_something_to_run(target, scripts, has_binding_gyp=False), (
        f"{scripts!r} has no script"
    )


@pytest.mark.parametrize(
    ("target", "expected"), [("github:org/tool", True), ("^1.0.0", False)]
)
def test_the_decision_through_the_files_is_the_same(
    tmp_path: Path, target: str, expected: bool
) -> None:
    """The recorded target and the script map are read from where Bun puts them."""
    package = tmp_path / "node_modules/tool"
    package.mkdir(parents=True)
    (package / "package.json").write_text(json.dumps({"scripts": {"prepare": "true"}}))
    (tmp_path / "package.json").write_text(
        json.dumps({"dependencies": {"tool": target}})
    )

    assert bun_trust.may_have_scripts(str(tmp_path), "tool") is expected, target
