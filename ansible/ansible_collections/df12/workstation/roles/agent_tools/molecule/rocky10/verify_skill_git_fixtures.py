#!/usr/bin/env python3
"""Assert local Git-cache and installed-pack contracts in Rocky 10 Molecule."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import stat
import sys
import typing as typ
from pathlib import Path

from fixture_git_runner import FixtureGit
from fixture_git_support import (
    EXECUTABLE_MODE,
    FIXTURE_REPOSITORIES,
    GIT_EXECUTABLE_MODE,
    GIT_REGULAR_FILE_MODE,
    HELPER_EXECUTABLES,
    MANIFEST_VERSION,
    PRIVATE_MODE,
    REGULAR_FILE_MODE,
    SUBAGENT_MANIFEST,
    PackExpectation,
    PackSource,
    expected_native_roots,
    expected_pack_files,
    expected_publications,
    file_url,
    fixture_git_environment,
    require,
    resolve_fixture_git_binary,
    slug,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

VERIFY_COMMAND = "verify"
VERIFY_ARGUMENT_COUNT = 2
CLI_USAGE_FAILURE = 2
VERIFY_USAGE = "usage: verify_skill_git_fixtures.py verify GIT_ROOT"


@dataclasses.dataclass(slots=True)
class _FixtureVerification:
    """Read-only Git and path context shared by fixture assertions."""

    git: FixtureGit
    git_root: Path
    cache_root: Path

    def git_output(self, repository: Path | None, arguments: cabc.Sequence[str]) -> str:
        """Run Git in the shared isolated fixture environment.

        Returns
        -------
        str
            Standard output with surrounding whitespace removed.

        Notes
        -----
        CalledProcessError
            If Git exits unsuccessfully.
        """
        return self.git.output(arguments, repository)

    def assert_cache(self, repository: Path, version: str) -> PackSource:
        """Validate the bare cache, exact origin, and requested repository ref.

        Returns
        -------
        PackSource
            Fixture source identity and resolved commit.

        Notes
        -----
        CalledProcessError
            If a Git query fails.
        RuntimeError
            If the cache, origin, or selected ref is incorrect.
        """
        url = file_url(repository)
        cache = self.cache_root / slug(url)
        require(cache.is_dir() and not cache.is_symlink(), f"Missing cache: {cache}")
        require(
            stat.S_IMODE(cache.stat().st_mode) == PRIVATE_MODE,
            f"Cache must be private: {cache}",
        )
        bare = self.git_output(
            None,
            ("--git-dir", str(cache), "rev-parse", "--is-bare-repository"),
        )
        require(bare == "true", f"Cache is not bare: {cache}")
        origin = self.git_output(
            None, ("--git-dir", str(cache), "config", "--get", "remote.origin.url")
        )
        require(origin == url, f"Cache origin mismatch for {cache}: {origin}")
        reference = "refs/agent-skills/" + hashlib.sha256(version.encode()).hexdigest()
        cached_commit = self.git_output(
            None,
            (
                "--git-dir",
                str(cache),
                "rev-parse",
                "--verify",
                f"{reference}^{{commit}}",
            ),
        )
        source_commit = self.git_output(
            repository, ("rev-parse", "--verify", f"{version}^{{commit}}")
        )
        require(
            cached_commit == source_commit,
            f"Cache ref {version!r} does not match source {repository}",
        )
        fixture = next(
            item for item in FIXTURE_REPOSITORIES if item[0] == repository.name
        )
        return PackSource(fixture[1], version, url, source_commit)

    def assert_pack(self, skills_root: Path, expected: PackExpectation) -> None:
        """Compare installed bytes, modes, blobs, provenance, and owner sets."""
        self._assert_pack_manifest(expected)
        self._assert_pack_contents(skills_root, expected)

    @staticmethod
    def _assert_pack_manifest(expected: PackExpectation) -> None:
        """Verify source provenance, owner selections, and file inventory."""
        name, source, entry, owners = (
            expected.name,
            expected.source,
            expected.entry,
            expected.owners,
        )
        require(entry["source"] == source.url, f"Wrong source recorded for {name}")
        require(
            entry["version"] == source.version,
            f"Wrong version recorded for {name}",
        )
        require(
            entry["commit"] == source.commit,
            f"Wrong commit recorded for {name}",
        )
        require(
            entry["owners"] == sorted(owners),
            f"Wrong owners recorded for {name}",
        )
        selections = entry["selections"]
        require(
            set(selections) == set(owners),
            f"Wrong selections recorded for {name}",
        )
        expected_selection = {
            "source": source.url,
            "version": source.version,
            "commit": source.commit,
        }
        require(
            all(selections[owner] == expected_selection for owner in owners),
            f"Wrong owner provenance recorded for {name}",
        )
        expected_files = expected_pack_files(name)
        require(
            set(entry["files"]) == set(expected_files),
            f"Wrong file inventory for {name}",
        )

    def _assert_pack_contents(
        self, skills_root: Path, expected: PackExpectation
    ) -> None:
        """Compare installed pack bytes and modes with their cached Git blobs."""
        pack = skills_root / expected.name
        require(pack.is_dir() and not pack.is_symlink(), f"Missing pack: {pack}")
        paths = list(pack.rglob("*"))
        require(
            not any(path.is_symlink() for path in paths),
            f"Unexpected symlink in {pack}",
        )
        installed_files = {
            path.relative_to(pack).as_posix() for path in paths if path.is_file()
        }
        expected_files = expected_pack_files(expected.name)
        require(installed_files == set(expected_files), f"Incomplete pack: {pack}")
        for relative in expected_files:
            self._assert_pack_file(skills_root, expected, relative)

    def _assert_pack_file(
        self,
        skills_root: Path,
        expected: PackExpectation,
        relative: str,
    ) -> None:
        """Compare one installed file with its exact source blob and manifest."""
        name, source = expected.name, expected.source
        content, mode = expected_pack_files(name)[relative]
        installed = skills_root / name / relative
        require(
            installed.read_bytes() == content,
            f"Pack bytes differ: {installed}",
        )
        require(
            stat.S_IMODE(installed.stat().st_mode) == mode,
            f"Pack file mode differs: {installed}",
        )
        manifest_file = expected.entry["files"][relative]
        git_mode = (
            GIT_EXECUTABLE_MODE if mode == EXECUTABLE_MODE else GIT_REGULAR_FILE_MODE
        )
        require(
            manifest_file["mode"] == git_mode,
            f"Manifest mode differs: {name}/{relative}",
        )
        source_blob = self.git_output(
            None,
            (
                "--git-dir",
                str(self.cache_root / slug(source.url)),
                "rev-parse",
                f"{source.commit}:{source.layout}/{name}/{relative}",
            ),
        )
        require(
            manifest_file["blob"] == source_blob,
            f"Manifest blob differs from source: {name}/{relative}",
        )


def _assert_helper_runtime(context: _FixtureVerification, home: Path) -> None:
    """Verify helper consumers still receive the staged executable files."""
    source_root = context.git_root / "agent-helper-scripts"
    for name in HELPER_EXECUTABLES:
        source = source_root / name
        installed = home / ".local" / "bin" / name
        expected = b"#!/bin/sh\nexit 0\n"
        require(
            (source.read_bytes(), stat.S_IMODE(source.stat().st_mode))
            == (expected, EXECUTABLE_MODE),
            f"Invalid helper source: {source}",
        )
        require(
            (installed.read_bytes(), stat.S_IMODE(installed.stat().st_mode))
            == (expected, PRIVATE_MODE),
            f"Invalid installed helper: {installed}",
        )
        require(
            not context.git_output(source_root, ("cat-file", "-e", f"HEAD:{name}")),
            f"Helper was not committed: {source}",
        )
    subagents = source_root / "agents" / "subagents.yml"
    require(
        (subagents.read_bytes(), stat.S_IMODE(subagents.stat().st_mode))
        == (SUBAGENT_MANIFEST, REGULAR_FILE_MODE),
        f"Invalid subagent manifest: {subagents}",
    )
    require(
        not context.git_output(
            source_root, ("cat-file", "-e", "HEAD:agents/subagents.yml")
        ),
        "Subagent manifest was not committed",
    )
    committed_manifest = context.git_output(
        source_root, ("show", "HEAD:agents/subagents.yml")
    )
    require(
        committed_manifest == SUBAGENT_MANIFEST.decode().strip(),
        "Committed subagent manifest differs from the expected fixture",
    )


def _assert_native_roots(
    context: _FixtureVerification,
    home: Path,
    sources: dict[str, PackSource],
) -> None:
    """Verify each enabled agent root, manifest scope, owners, and browser filter."""
    publications = expected_publications()
    all_packs = set(publications)
    for root_name, (skills_root, owners, pack_names) in expected_native_roots(
        home, all_packs
    ).items():
        manifest_path = skills_root / ".agent-skills-git.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = manifest.get("packs", {})
        require(
            manifest.get("version") == MANIFEST_VERSION,
            f"Invalid manifest: {manifest_path}",
        )
        require(
            set(entries) == pack_names,
            f"Wrong repository scope in {root_name} manifest",
        )
        if root_name == "deepseek":
            require(
                stat.S_IMODE(skills_root.stat().st_mode) == PRIVATE_MODE,
                "DeepSeek skill root must remain private",
            )
        for pack_name in pack_names:
            repository_name = publications[pack_name]
            context.assert_pack(
                skills_root,
                PackExpectation(
                    pack_name,
                    sources[repository_name],
                    entries[pack_name],
                    owners,
                ),
            )
        require(
            not (skills_root / "browser-fixture-sibling").exists(),
            f"Unselected browser sibling was installed in {skills_root}",
        )


def verify_fixture_repositories(git_root: Path) -> None:
    """Verify cache layout, source pairing, ownership manifests, and installed packs.

    Parameters
    ----------
    git_root : pathlib.Path
        Disposable managed-user ``~/git`` directory containing local sources.

    Notes
    -----
    FileNotFoundError
        If Git is unavailable in the constrained system lookup path.
    RuntimeError
        If any observable integration contract fails.
    CalledProcessError
        If a Git query fails.
    """
    home = git_root.parent
    cache_root = home / ".cache" / "agent-skills-git"
    require(cache_root.is_dir(), f"Missing skill cache root: {cache_root}")
    require(
        stat.S_IMODE(cache_root.stat().st_mode) == PRIVATE_MODE,
        f"Skill cache root must be private: {cache_root}",
    )
    context = _FixtureVerification(
        FixtureGit(resolve_fixture_git_binary(), fixture_git_environment()),
        git_root,
        cache_root,
    )
    sources: dict[str, PackSource] = {}
    for name, _layout, _packs in FIXTURE_REPOSITORIES:
        repository = git_root / name
        version = "v0.34.0" if name == "agent-browser" else "main"
        sources[name] = context.assert_cache(repository, version)
        require(
            not context.git_output(repository, ("status", "--porcelain")),
            f"Fixture source has uncommitted files: {repository}",
        )
    browser = context.git_output(
        git_root / "agent-browser",
        ("rev-parse", "--verify", "refs/tags/v0.34.0^{commit}"),
    )
    require(
        browser == sources["agent-browser"].commit,
        "Browser tag/cache commit mismatch",
    )

    _assert_native_roots(context, home, sources)
    _assert_helper_runtime(context, home)


def main(arguments: cabc.Sequence[str] | None = None) -> int:
    """Run read-only assertions for the supplied local Git fixture root.

    Parameters
    ----------
    arguments : collections.abc.Sequence of str or None, optional
        CLI mode and path, defaulting to ``sys.argv[1:]``.

    Returns
    -------
    int
        Zero when the fixture assertions pass.

    Notes
    -----
    FileNotFoundError
        If Git is unavailable in the constrained system lookup path.
    CalledProcessError
        If a Git query fails.
    RuntimeError
        If any observable integration contract fails.
    """
    values = list(sys.argv[1:] if arguments is None else arguments)
    if len(values) != VERIFY_ARGUMENT_COUNT or values[0] != VERIFY_COMMAND:
        print(VERIFY_USAGE, file=sys.stderr)
        return CLI_USAGE_FAILURE
    verify_fixture_repositories(Path(values[1]))
    print("verified=true")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
