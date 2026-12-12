"""The images the Molecule scenarios run, and the report of pulling them.

Every scenario in this repository sets ``pre_build_image: true``, so Molecule
never builds an image and the only image work in a run is the registry pull.
That pull is paid once per run rather than once per scenario, because the
scenarios share the runner's Podman store, and nothing caches the store. The
question of whether the store is worth caching cannot be answered from scenario
time, which hides the pull inside the first scenario that needs each image, so
the pull is measured on its own.

The image list is discovered from the scenarios rather than kept beside them. A
list kept beside them drifts the moment a scenario changes its platform, and a
measurement of images the lane does not run is worse than no measurement at
all.

Everything here reads a directory tree: this module finds the scenarios, parses
them, and refuses a tree it cannot read in full. What a platform entry must say
for its image to count as a pull is a judgement over a mapping already in
memory and lives in :mod:`ci_platform_policy`, which touches no filesystem at
all. The records a run is reported in, and the rendering, live in
:mod:`ci_pull_report`, which cannot fail; the measurement that decides what is
pulled and times each pull lives in :mod:`ci_image_store`; and the process
boundary that runs Podman lives in :mod:`ci_podman_store`.
"""

from __future__ import annotations

import stat
import typing as typ

import yaml
from ci_platform_policy import ScenarioImageError, platform_image

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

__all__ = ["scenario_images", "scenario_paths"]

# Molecule keeps one configuration per scenario directory, so this shape
# reaches every scenario of every role, in either the top-level tree or a
# collection, without naming any of them.
# A scenario is `molecule.yml` one directory below a directory named
# `molecule`, at any depth. Kept as its three parts rather than as a glob:
# the tree is walked explicitly so an unreadable directory is reported
# rather than skipped, and `Path.glob` has no way to report one.
SCENARIO_DIRECTORY: typ.Final = "molecule"
SCENARIO_FILE: typ.Final = "molecule.yml"
# An unexpanded Jinja delimiter in an image reference cannot be pulled ahead of
# the scenario that renders it. All three opening forms are refused: an
# expression, a statement and a comment each leave text Podman would take for
# part of the reference.


def _parse_scenario(path: Path) -> cabc.Mapping[str, object]:
    """Parse one scenario configuration.

    Parameters
    ----------
    path
        The ``molecule.yml`` to read.

    Returns
    -------
    cabc.Mapping[str, object]
        The parsed configuration.

    Raises
    ------
    ScenarioImageError
        When the file cannot be read, decoded or parsed, or does not parse to
        a mapping. Each is a collection failure: continuing past one would
        measure a subset of the lane's images and report it as the whole.
        A file that is not UTF-8 raises ``UnicodeDecodeError`` from the read
        rather than ``OSError``, so it is caught here too; left uncaught it
        would leave the scenario tree by a path that names no scenario.
    """
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
        message = f"reading scenario {path} failed: {error}"
        raise ScenarioImageError(message) from error
    if not isinstance(document, dict):
        message = f"{path}: scenario must parse to a mapping, got {type(document)}"
        raise ScenarioImageError(message)
    return typ.cast("cabc.Mapping[str, object]", document)


def _scenario_platform_images(path: Path) -> tuple[str, ...]:
    """Read every image one scenario declares.

    Parameters
    ----------
    path
        The ``molecule.yml`` to read.

    Returns
    -------
    tuple[str, ...]
        The images, in declaration order.

    Raises
    ------
    ScenarioImageError
        When the scenario declares no platform list. A scenario without
        platforms runs nothing, so it is a defect rather than a case to skip.
    """
    platforms = _parse_scenario(path).get("platforms")
    if not isinstance(platforms, list) or not platforms:
        message = f"{path}: scenario declares no platforms"
        raise ScenarioImageError(message)
    return tuple(
        platform_image(platform, path)
        for platform in typ.cast("list[object]", platforms)
    )


def _stat_scenario(candidate: Path) -> bool | OSError:
    """Stat one candidate scenario file without letting the stat escape.

    Only "no such file" means absent: ENOENT and ENOTDIR read as False. Any
    other failure, EACCES above all, is returned rather than raised, because
    it is outside the walk's handler and would otherwise escape past the
    ``ScenarioImageError`` the caller documents. ``Path.is_file`` is not used:
    from Python 3.14 it reports False for every ``OSError``, so an unreadable
    candidate would read as absent and the measurement would be incomplete
    while reporting success.

    Parameters
    ----------
    candidate
        The path a scenario file would have.

    Returns
    -------
    bool | OSError
        Whether the file exists, or the error that prevented knowing.
    """
    try:
        mode = candidate.stat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as error:
        return error
    return stat.S_ISREG(mode)


def _scenarios_in(
    directory: Path, subdirectories: cabc.Iterable[str]
) -> tuple[list[Path], list[OSError]]:
    """Collect the scenario files one ``molecule`` directory holds.

    Parameters
    ----------
    directory
        A directory named ``molecule``.
    subdirectories
        Its immediate subdirectories, one per candidate scenario.

    Returns
    -------
    tuple[list[Path], list[OSError]]
        The scenario files present, and every stat that failed.
    """
    outcomes = {
        candidate: _stat_scenario(candidate)
        for candidate in (directory / name / SCENARIO_FILE for name in subdirectories)
    }
    present = [candidate for candidate, outcome in outcomes.items() if outcome is True]
    unreadable = [
        outcome for outcome in outcomes.values() if isinstance(outcome, OSError)
    ]
    return present, unreadable


def scenario_paths(root: Path) -> tuple[Path, ...]:
    """Every scenario file under a tree, sorted, refusing a directory it cannot read.

    Parameters
    ----------
    root
        The directory to search.

    Returns
    -------
    tuple[Path, ...]
        Each ``molecule/<scenario>/molecule.yml``, sorted.

    Raises
    ------
    ScenarioImageError
        When any directory in the tree cannot be listed. ``Path.glob``
        swallows such a failure and returns what it could reach, so a
        partially unreadable tree would yield a subset of the scenarios and
        the run would report a complete measurement of an incomplete list.
        A measurement that understates its own cost is worse than one that
        fails, because nothing downstream can tell the two apart.
    """
    # The walk collects its failures rather than raising from the callback,
    # so the refusal is visible here, where the function's contract is.
    failures: list[OSError] = []
    found: list[Path] = []
    for directory, subdirectories, _files in root.walk(on_error=failures.append):
        if directory.name == SCENARIO_DIRECTORY:
            present, unreadable = _scenarios_in(directory, subdirectories)
            found.extend(present)
            failures.extend(unreadable)
    if failures:
        first = failures[0]
        message = f"could not read {first.filename} under {root}: {first}"
        raise ScenarioImageError(message) from first
    return tuple(sorted(found))


def scenario_images(root: Path) -> tuple[str, ...]:
    """Discover every image the scenarios under a tree run.

    Parameters
    ----------
    root
        The directory to search. Required: the caller names the tree it
        means, so a measurement cannot silently read another checkout.

    Returns
    -------
    tuple[str, ...]
        Each distinct image, sorted, so the report's order does not depend on
        the filesystem's.

    Raises
    ------
    ScenarioImageError
        When the tree holds no scenario at all, which would otherwise report
        a pull cost of zero for a lane that pulls on every run, or when a
        directory in the tree cannot be read.
    """
    paths = scenario_paths(root)
    if not paths:
        message = f"no Molecule scenario found under {root}"
        raise ScenarioImageError(message)
    images = {image for path in paths for image in _scenario_platform_images(path)}
    return tuple(sorted(images))
