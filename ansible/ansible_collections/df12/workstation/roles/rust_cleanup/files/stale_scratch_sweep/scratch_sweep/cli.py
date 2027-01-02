"""Command line: ``stale-scratch-sweep [--dry-run] [--config FILE]``."""

import argparse
import fcntl
import os
import sys
import time
from pathlib import Path

from . import config
from .activity import ProbeError
from .judging import failed
from .quarantine import Journal
from .sweep import Report, Sweeper


def _state_home() -> Path:
    """Return where the lock and journal live.

    Returns
    -------
    pathlib.Path
        The directory.
    """
    value = os.environ.get("XDG_STATE_HOME", "")
    base = Path(value) if value.startswith("/") else Path.home() / ".local/state"
    return base / "stale-scratch-sweep"


def _config_path() -> Path:
    """Return the default glob list.

    Returns
    -------
    pathlib.Path
        The file.
    """
    value = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(value) if value.startswith("/") else Path.home() / ".config"
    return base / "stale-scratch-sweep.conf"


def _parser() -> argparse.ArgumentParser:
    """Build the argument parser.

    Returns
    -------
    argparse.ArgumentParser
        The parser.
    """
    parser = argparse.ArgumentParser(
        prog="stale-scratch-sweep",
        description="Remove scratch directories that nothing has used.",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="remove and move nothing"
    )
    parser.add_argument("--config", type=Path, default=_config_path())
    parser.add_argument(
        "--remove-git", action="store_true", help="do not keep trees holding .git"
    )
    parser.add_argument("--state-directory", type=Path, default=_state_home())
    parser.add_argument(
        "--time-budget",
        type=float,
        default=3000,
        help="seconds after which no new batch starts",
    )
    parser.add_argument("--verbose", action="store_true", help="list kept trees")
    return parser


def _at_least(*, partial: bool) -> str:
    """Return the words that mark a size as partial.

    Returns
    -------
    str
        ``"at least "`` or nothing.
    """
    return "at least " if partial else ""


def render(report: Report, *, dry_run: bool, verbose: bool) -> str:
    """Return the text of a run's report.

    Returns
    -------
    str
        The report.

    Examples
    --------
    >>> print(render(Report(), dry_run=True, verbose=False))
    would remove 0 directories, about 0 bytes; kept 0
    processes not inspectable: 0 (what they use is not protected by that)
    """
    verb = "would remove" if dry_run else "removed"
    lines = [f"{verb}: {path} ({size} bytes)" for path, size in report.removed]
    lines += [f"recovery: {note}" for note in report.notes]
    if verbose:
        sizes = dict(report.git)
        lines += [
            f"kept: {path} ({reason}, {_at_least(partial=path in report.unmeasured)}"
            f"{sizes[path]} bytes)"
            if path in sizes
            else f"kept: {path} ({reason})"
            for path, reason in report.kept
        ]
    total = sum(size for _, size in report.removed)
    lines.append(
        f"{verb} {len(report.removed)} directories, about {total} bytes; "
        f"kept {len(report.kept)}"
    )
    lines += [f"  {reason}: {count}" for reason, count in report.reasons().items()]
    if report.git:
        held = sum(size for _, size in report.git)
        how = "at least" if report.unmeasured else "about"
        lines.append(f"kept as git: {len(report.git)} directories, {how} {held} bytes")
    # Always given, so that none can be told from not reported.
    lines.append(
        f"processes not inspectable: {report.hidden_processes} "
        "(what they use is not protected by that)"
    )
    return "\n".join(line.encode(errors="backslashreplace").decode() for line in lines)


def main(argv: list[str]) -> int:
    """Run one sweep and return the exit status.

    Returns
    -------
    int
        Zero on success.

    Examples
    --------
    >>> import contextlib, io, tempfile
    >>> out = io.StringIO()
    >>> with tempfile.TemporaryDirectory() as root, contextlib.redirect_stdout(out):
    ...     conf = Path(root, "conf")
    ...     _ = conf.write_text("")
    ...     status = main(["--config", str(conf), "--state-directory", root])
    >>> status, out.getvalue().splitlines()[0]
    (0, 'removed 0 directories, about 0 bytes; kept 0')
    """
    options = _parser().parse_args(argv)
    if os.getuid() == 0:
        sys.stderr.write("stale-scratch-sweep: refusing to run as root\n")
        return 2
    options.state_directory.mkdir(parents=True, exist_ok=True)
    # One sweep at a time for this user; a second waits its turn.
    with (options.state_directory / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        sweeper = Sweeper(
            Journal(options.state_directory / "journal"),
            dry_run=options.dry_run,
            deadline=time.monotonic() + options.time_budget,
        )
        try:
            unseen: list[tuple[str, OSError]] = []
            candidates = list(
                config.load(
                    options.config,
                    remove_git=options.remove_git,
                    unseen=lambda match, error: unseen.append((match, error)),
                )
            )
            report = sweeper.run(candidates)
        except (OSError, config.ConfigError, ProbeError) as error:
            sys.stderr.write(f"stale-scratch-sweep: {error}\n")
            return 1
    for match, error in unseen:
        sys.stderr.write(f"stale-scratch-sweep: cannot look at {match!r}: {error}\n")
        report.kept.append((match, failed(error)))
    text = render(report, dry_run=options.dry_run, verbose=options.verbose)
    sys.stdout.write(f"{text}\n")
    return 0
