#!/usr/bin/env python3
"""Pull the Molecule scenario images, timed, before the scenarios run.

The Molecule lane pays a registry pull on every run, once per run rather than
once per scenario, because the scenarios share the runner's Podman store and
nothing caches it. Whether that store is worth caching is a measured question:
an archive that costs more to restore and load than the pull it avoids is
removed under the estate's rule, and this shape's binding constraint is free
disk, which an archive tightens.

Pulling here, before the scenarios start, makes the figure visible on its own.
Molecule then finds each image present and its own pull is a no-op, so the
lane's scenario time no longer hides the cost.

This module owns the measurement: which images are pulled, in what order, how
each is timed and what is reported. The images come from
:mod:`ci_scenario_images`, which reads the scenarios themselves, and the store
they are pulled into comes from :mod:`ci_podman_store`, which owns the process
boundary.
"""

from __future__ import annotations

import argparse
import time
import typing as typ
from pathlib import Path

from ci_environment import environment_default
from ci_image_identity import (
    IMAGE_IDENTITIES_FILENAME,
    ImageIdentityPublicationError,
    write_image_identities,
)
from ci_platform_policy import ScenarioImageError
from ci_podman_store import (
    ImageRecord,
    ImageStore,
    PodmanError,
    PodmanImageStore,
    resolve_podman,
)
from ci_pull_report import ImagePull, Measurement, StoreReading, render_report
from ci_scenario_images import scenario_images
from ci_step_summary import ReportPublicationError, publish_report
from ci_subcommand import dispatch_subcommand

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = ["ReportPublicationError", "main", "measure_pulls"]


SCENARIO_ROOT_ENV: typ.Final = "CI_SCENARIO_ROOT"
SUMMARY_ENV: typ.Final = "CI_IMAGE_STORE_SUMMARY"
# The heading this script publishes under on a shared run summary page.
SUMMARY_HEADING: typ.Final = "Molecule image pull"
LOG_DIRECTORY_ENV: typ.Final = "MOLECULE_LOG_DIRECTORY"
# The scenarios live under this repository's ``ansible`` tree, beside the
# roles they exercise. The default is named here, once, so a workflow step is
# a bare invocation and every other caller says which tree it means.
DEFAULT_SCENARIO_ROOT: typ.Final = Path(__file__).resolve().parents[1] / "ansible"


def measure_pulls(
    images: cabc.Sequence[str],
    store: ImageStore,
    clock: cabc.Callable[[], float] = time.monotonic,
) -> Measurement:
    """Pull each image in turn and record what it cost.

    Parameters
    ----------
    images
        The images to pull, in the order to pull them.
    store
        The store to pull into.
    clock
        The monotonic clock to time with. Injected so a test measures a
        script rather than a registry.

    Returns
    -------
    Measurement
        One entry per image pulled, and the store's state afterwards. The
        store is read once, after every pull, so the reading describes the
        state the scenarios start from.
    """
    durations = [(image, _timed_pull(image, store, clock)) for image in images]
    records = store.image_records()
    pulls = tuple(_image_pull(image, seconds, records) for image, seconds in durations)
    reading = StoreReading(
        images=len(records),
        size_bytes=sum(record.size_bytes for record in records.values()),
    )
    return Measurement(pulls=pulls, store=reading)


def _timed_pull(
    image: str, store: ImageStore, clock: cabc.Callable[[], float]
) -> float:
    """Pull one image and return its elapsed seconds.

    Parameters
    ----------
    image
        The image reference to pull.
    store
        The store to pull into.
    clock
        The monotonic clock to time with.

    Returns
    -------
    float
        Elapsed seconds across the pull alone.
    """
    started = clock()
    store.pull(image)
    return clock() - started


def _image_pull(
    image: str, seconds: float, records: cabc.Mapping[str, ImageRecord]
) -> ImagePull:
    """Build a pull record from the one post-pull store reading.

    Parameters
    ----------
    image
        The image that was pulled.
    records
        Store records keyed by image reference.

    Returns
    -------
    ImagePull
        The pull's elapsed time, size and resolved identity.

    Raises
    ------
    PodmanError
        When the store does not hold the image that was just pulled. That is
        a pull which reported success without leaving anything behind, and
        reporting it as a zero-byte image would hide it.
    """
    try:
        record = records[image]
    except KeyError as error:
        message = f"{image} is absent from the store after its pull"
        raise PodmanError(message) from error
    return ImagePull(
        image=image,
        seconds=seconds,
        size_bytes=record.size_bytes,
        image_id=record.image_id,
        digest=record.digest,
    )


def _pull(arguments: argparse.Namespace) -> int:
    """Pull every scenario image and report what it cost.

    Parameters
    ----------
    arguments
        The parsed invocation.

    Returns
    -------
    int
        The process exit status.
    """
    images = scenario_images(Path(arguments.scenario_root))
    store = PodmanImageStore(resolve_podman(arguments.podman))
    measurement = measure_pulls(images, store)
    if arguments.identity_output:
        write_image_identities(measurement, Path(arguments.identity_output))
    report = render_report(measurement.pulls, measurement.store)
    return publish_report(
        report, destination=arguments.summary, heading=SUMMARY_HEADING
    )


def _parser() -> argparse.ArgumentParser:
    """Build the argument parser, defaulting every value from the environment.

    Returns
    -------
    argparse.ArgumentParser
        The configured parser.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="subcommand", required=True)
    pull = subcommands.add_parser("pull")
    pull.add_argument(
        "--scenario-root",
        default=environment_default(SCENARIO_ROOT_ENV) or str(DEFAULT_SCENARIO_ROOT),
    )
    pull.add_argument("--summary", default=environment_default(SUMMARY_ENV))
    log_directory = environment_default(LOG_DIRECTORY_ENV)
    identity_default = (
        str(Path(log_directory) / IMAGE_IDENTITIES_FILENAME) if log_directory else None
    )
    pull.add_argument("--identity-output", default=identity_default)
    pull.add_argument("--podman", default="podman")
    pull.set_defaults(handler=_pull)
    return parser


def main(argv: cabc.Sequence[str] | None = None) -> int:
    """Run one subcommand.

    Parameters
    ----------
    argv
        The command-line arguments, excluding the program name.

    Returns
    -------
    int
        The process exit status; non-zero when the measurement could not be
        taken, so a collection failure stops the lane rather than reporting a
        pull that never happened.
    """
    return dispatch_subcommand(
        lambda: _parser().parse_args(argv),
        errors=(
            ScenarioImageError,
            PodmanError,
            ReportPublicationError,
            ImageIdentityPublicationError,
        ),
        label="error",
    )


if __name__ == "__main__":  # pragma: no cover - module entry point
    raise SystemExit(main())
