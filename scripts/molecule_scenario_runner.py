#!/usr/bin/env python3
"""Run independently callable Molecule Make targets with bounded concurrency."""

import argparse
import collections.abc as cabc
import dataclasses
import sys

from molecule_scenario_adapters import host_processor_count, production_runtime
from molecule_scenario_policy import (
    SCENARIO_TARGET_PREFIX,
    RunnerConfig,
    default_worker_count,
    scenario_suffix,
)
from molecule_scenario_scheduler import run_scenarios

__all__ = ["RunnerConfig", "default_worker_count", "main", "scenario_suffix"]

POSITIVE_INTEGER_ERROR = "must be at least one"
WHOLE_NUMBER_ERROR = "must be a whole number"


@dataclasses.dataclass(frozen=True, slots=True)
class _Invocation:
    """Bind one command line to a configuration and a log directory.

    Parameters
    ----------
    config:
        Validated scheduler configuration for the requested targets.
    log_directory:
        Host directory the run's retained logs are written into. It stays out
        of the configuration because the scheduler never handles it: the log
        store adapter is bound to it here, at the composition root, and the
        scheduler only ever names a log.
    """

    config: RunnerConfig
    log_directory: str


def _positive_integer(value: str) -> int:
    """Parse an argparse value that must be greater than zero.

    Returns
    -------
    int
        Parsed value, guaranteed to be at least one.

    Raises
    ------
    ArgumentTypeError
        If *value* is not a positive integer.
    """
    try:
        parsed = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(WHOLE_NUMBER_ERROR) from None
    if parsed < 1:
        raise argparse.ArgumentTypeError(POSITIVE_INTEGER_ERROR)
    return parsed


def _reject_invalid_targets(
    parser: argparse.ArgumentParser, targets: cabc.Sequence[str]
) -> None:
    """Reject targets the scheduler cannot start or clean up.

    Rejections are reported through :meth:`argparse.ArgumentParser.error`,
    which exits the process. Only private ``molecule-scenario-*`` Make targets
    are accepted, because each has a matching ``molecule-cleanup-*`` destroy
    target for the scheduler to fall back on.
    """
    duplicate_targets = sorted({
        target for target in targets if targets.count(target) > 1
    })
    if duplicate_targets:
        parser.error(f"duplicate targets: {', '.join(duplicate_targets)}")
    foreign_targets = sorted({
        target for target in targets if not target.startswith(SCENARIO_TARGET_PREFIX)
    })
    if foreign_targets:
        parser.error(
            f"targets must start with {SCENARIO_TARGET_PREFIX}: "
            f"{', '.join(foreign_targets)}"
        )


def _parse_args(
    arguments: cabc.Sequence[str] | None = None,
) -> _Invocation:
    """Parse command-line arguments into one scheduler invocation.

    Returns
    -------
    _Invocation
        Validated configuration and the host log directory it is bound to.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--jobs",
        type=_positive_integer,
        default=default_worker_count(host_processor_count()),
    )
    parser.add_argument("--run-suffix", required=True)
    parser.add_argument("--log-directory", required=True)
    parser.add_argument("--make", default="make")
    parser.add_argument("targets", nargs="+")
    namespace = parser.parse_args(arguments)
    _reject_invalid_targets(parser, namespace.targets)
    return _Invocation(
        config=RunnerConfig(
            jobs=namespace.jobs,
            run_suffix=namespace.run_suffix,
            make=namespace.make,
            targets=tuple(namespace.targets),
        ),
        log_directory=namespace.log_directory,
    )


def main(arguments: cabc.Sequence[str] | None = None) -> int:
    """Run the Molecule scheduler command-line interface.

    This is the composition root: the host's processor count, the run's log
    directory, and the operating-system adapters are all chosen here, so the
    scheduler and the scenario lifecycle below it receive an injected runtime
    rather than reaching for one.

    Parameters
    ----------
    arguments:
        Optional argument sequence. ``None`` reads from ``sys.argv``.

    Returns
    -------
    int
        Process exit status from :func:`run_scenarios`.
    """
    invocation = _parse_args(arguments)
    with production_runtime(invocation.log_directory) as runtime:
        return run_scenarios(invocation.config, runtime)


if __name__ == "__main__":
    sys.exit(main())
