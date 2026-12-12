"""Guard the boundary between public-bound and private paths.

The repository is split into a public upstream and a private consumer (see the
split ExecPlan). Three path lists classify every tracked path: the manifest
names the public-bound paths, the private list names paths that never leave,
and the split-pending list names units that must be divided before they can be
classified. This command checks two things.

``INV-MANIFEST-TOTAL``
    Every tracked path matches exactly one list. A new file cannot be silently
    public or silently private, so this fails in every mode.

``INV-GUARD-SOUND`` and ``INV-GUARD-SCOPE``
    Every deny-list match in a public-bound file is reported unless the
    allowlist excuses it, and no file outside the manifest is read or reported.

In ``report`` mode findings are printed and the exit status stays 0; in
``block`` mode any finding exits 1. A usage error (an unreadable or malformed
control file, or no Git repository) exits 2. Output names the path, line and
class of each finding and never the matched text unless ``--show-matches`` is
given, because CI logs are retained.

The scanner is generic: it holds no private identifier. Which paths are
public-bound, and what counts as private, come from the files named on the
command line.
"""

from __future__ import annotations

import argparse
import subprocess  # ruff: ignore[suspicious-subprocess-import] - runs ``git ls-files``.
import sys
import typing as typ
from pathlib import Path

from public_boundary_globs import matches_any, parse_path_list
from public_boundary_lists import (
    Classification,
    PathLists,
    classify,
    classify_paths,
    parse_lists,
)
from public_boundary_report import ScanResult, render_report
from public_boundary_rules import (
    AllowEntry,
    DenyPattern,
    find_violations,
    parse_allowlist,
    parse_denylist,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "Classification",
    "PathLists",
    "ScanResult",
    "UsageError",
    "classify",
    "classify_paths",
    "main",
    "parse_lists",
    "scan",
    "tracked_paths",
]

EXIT_FAILED: typ.Final = 1
EXIT_USAGE: typ.Final = 2
# A tree with no private counterpart (the public repository) classifies every
# path as public and scans it with a generic pattern set, both held under
# ``public-boundary/``. A repository that keeps private paths passes its own
# control files on the command line.
_SOURCE_DEFAULTS: typ.Final = {
    "manifest": "public-boundary/manifest.txt",
    "private_paths": "public-boundary/private-paths.txt",
    "split_pending": "public-boundary/split-pending.txt",
    "patterns": "public-boundary/denylist.txt",
    "allowlist": "public-boundary/allow.toml",
}


class UsageError(Exception):
    """A control file or the repository could not be used; exit status 2."""


def scan(
    files: cabc.Mapping[str, str | None],
    lists: PathLists,
    patterns: cabc.Sequence[DenyPattern],
    allowlist: cabc.Sequence[AllowEntry],
) -> ScanResult:
    """Check totality, then scan only the public-bound files.

    Parameters
    ----------
    files : Mapping[str, str | None]
        Every tracked path; content may be ``None`` for binary files and need
        not be supplied for paths outside the manifest, whose content is never
        read.
    lists : PathLists
        The three classification lists.
    patterns : Sequence[DenyPattern]
        The labelled deny-list.
    allowlist : Sequence[AllowEntry]
        Narrow exceptions, each excusing one class on matching paths.

    Returns
    -------
    ScanResult
        Findings in public-bound files, plus any totality failures.
    """
    classes = classify_paths(files, lists)
    in_scope = {path: files[path] for path in classes.public}
    return ScanResult(
        find_violations(in_scope, patterns, allowlist),
        classes.unclassified,
        classes.ambiguous,
        len(in_scope),
        {**classes.counts, "tracked": len(files)},
    )


def _read_text(root: Path, path: str) -> str | None:
    """Read a file's text.

    Returns
    -------
    str | None
        The text, or ``None`` if the file is binary, absent or not a file.
    """
    target = root / path
    try:
        raw = target.read_bytes() if target.is_file() else b"\0"
        return None if b"\0" in raw else raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def tracked_paths(root: Path) -> list[str]:
    """List the repository's tracked paths with ``git ls-files -z``.

    Returns
    -------
    list[str]
        Sorted, de-duplicated repository-relative paths.

    Raises
    ------
    UsageError
        If Git cannot list the files.
    """
    try:
        completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell.
            ["git", "-C", str(root), "ls-files", "-z"],  # ruff: ignore[start-process-with-partial-path] - ambient git.
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        message = f"cannot list tracked files in {root}: {error}"
        raise UsageError(message) from error
    return sorted({
        name.decode("utf-8", "surrogateescape")
        for name in completed.stdout.split(b"\0")
        if name
    })


def _read_control(path: Path) -> str:
    """Read a control file.

    Returns
    -------
    str
        The file's text.

    Raises
    ------
    UsageError
        If the file cannot be read; the message names it.
    """
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        message = f"{path.name}: cannot read {path} ({error})"
        raise UsageError(message) from error


def _load[T](path: Path, parse: cabc.Callable[[str], T]) -> T:
    """Parse a control file.

    Returns
    -------
    T
        What *parse* makes of the file's text.

    Raises
    ------
    UsageError
        If the file cannot be read or *parse* rejects it; the message names it.
    """
    try:
        return parse(_read_control(path))
    except ValueError as error:
        message = f"{path.name}: {error}"
        raise UsageError(message) from error


def _parser() -> argparse.ArgumentParser:
    """Build the command-line parser.

    Returns
    -------
    argparse.ArgumentParser
        The parser for ``main``.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0])
    parser.add_argument(
        "--repository", default=".", help="repository root (default: .)"
    )
    for name, default in _SOURCE_DEFAULTS.items():
        flag = "--" + name.replace("_", "-")
        parser.add_argument(
            flag, default=default, help=f"control file (default: {default})"
        )
    parser.add_argument("--mode", choices=("report", "block"), default="report")
    parser.add_argument(
        "--show-matches",
        action="store_true",
        help="print the matched text; for local use, never in CI logs",
    )
    return parser


def _run(arguments: argparse.Namespace) -> int:
    """Load the controls and scan the repository.

    Returns
    -------
    int
        The exit status: 1 if totality fails, or in block mode on any finding.
    """
    root = Path(arguments.repository)

    def control(name: str) -> Path:
        """Resolve a control-file argument against the repository root.

        Returns
        -------
        Path
            The control file's path.
        """
        return root / getattr(arguments, name)

    lists = PathLists(
        *(
            _load(control(name), parse_path_list)
            for name in ("manifest", "private_paths", "split_pending")
        )
    )
    patterns = _load(control("patterns"), parse_denylist)
    allowlist = _load(control("allowlist"), parse_allowlist)
    paths = tracked_paths(root)
    files = {
        path: _read_text(root, path) if matches_any(path, lists.public) else None
        for path in paths
    }
    result = scan(files, lists, patterns, allowlist)
    print("\n".join(render_report(result, show_matches=arguments.show_matches)))
    has_findings = bool(result.violations)
    return (
        EXIT_FAILED
        if not result.is_total or (arguments.mode == "block" and has_findings)
        else 0
    )


def main(argv: cabc.Sequence[str] | None = None) -> int:
    """Run the guard.

    Parameters
    ----------
    argv : Sequence[str] | None
        Command-line arguments; ``None`` reads ``sys.argv``.

    Returns
    -------
    int
        0 on a pass, 1 on a failure, 2 on a usage error.
    """
    arguments = _parser().parse_args(argv)
    try:
        return _run(arguments)
    except UsageError as error:
        print(f"public-boundary: error: {error}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
