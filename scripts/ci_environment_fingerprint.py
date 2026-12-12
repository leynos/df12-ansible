"""Record the bounded facts that decide whether two Molecule runs compare.

Two runs of the scenario gate can only be compared when the things that set
their cost are the same: the runner class, the processor count the worker bound
was chosen against, the worker bound itself, the toolchain that actually
executed, the installed collections the callback comes from, the scenario
inventory, image references and resolved image identities, the commit, and
whether the run replaced a warm cache. This module records exactly those facts
and nothing else.

What it does *not* record is the point of it. The fingerprint is published in
the run's summary and retained with the logs, so it must not carry the complete
environment, a credential, an arbitrary host path, or an unbounded inventory.
The scenario inventory it does carry is bounded by the run itself: it names the
scenarios the scheduler launched, in its own order, and nothing about the host
that ran them. Every other field is drawn from a fixed allowlist: a repository
file, a recorded fact, a pinned version, a number, or an identifier the runner
supplied. Nothing is read from the ambient environment except the handful of
variables the workflow sets, and a fact that cannot be read is reported as
``unavailable`` rather than as a guess or a zero.

Two distinctions the report keeps are worth stating. A version the run
*executed* is read from the toolchain record the gate wrote, and the version
the lane *pinned* is published beside it under its own name: the gate
resolves `ansible-core` from its lock, so the two can differ, and a
comparison that saw only one of them would read two different instruments as
the same. Where a run did not record one, the executed version is
``unavailable``: this process runs a different interpreter from the gate, so
asking the toolchain it can see would describe the wrong run.

The file is written beside the scenario logs so a comparison still finds it
after the run's summary has scrolled away.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

import argparse
import collections.abc as cabc
import json
import os
import pathlib
import sys
import typing as typ

from ci_fingerprint_render import FINGERPRINT_FIELDS, Fact, render_fingerprint
from ci_image_identity import read_image_identities
from ci_run_inventory import collection_pins, scenario_images, scenario_inventory
from ci_run_records import (
    HARNESS_FIELDS,
    UNAVAILABLE,
    collection_versions,
    run_first_line,
    runner_class,
    toolchain_facts,
)
from ci_step_summary import append_markdown_summary
from molecule_toolchain_project import (
    ToolchainReportError,
    load_project,
    normalize_name,
)

__all__ = [
    "FINGERPRINT_FIELDS",
    "UNAVAILABLE",
    "collect_fingerprint",
    "main",
    "render_fingerprint",
]

# The repository root, resolved from this module so the facts read from the
# tree -- the pins and the commit -- describe one checkout.
REPOSITORY_ROOT: typ.Final[pathlib.Path] = pathlib.Path(__file__).resolve().parents[1]
# The locked project the Molecule lane installs from. Its manifest is the one
# place the `ansible-core` pin is written; the job no longer exports it as a
# variable, because a second copy would be free to drift from the first.
TOOLCHAIN_PROJECT_DIRECTORY: typ.Final[pathlib.Path] = (
    REPOSITORY_ROOT / "tools" / "molecule"
)
# The run's log directory, as the lane gave it to the gate. It is where the
# records this module reuses were written, so reading it is what lets the
# fingerprint describe the run that happened rather than the one this process
# is in.
LOG_DIRECTORY_ENV: typ.Final[str] = "MOLECULE_LOG_DIRECTORY"


def _environment(name: str) -> str:
    """Return one allowed environment fact, or :data:`UNAVAILABLE`.

    Returns
    -------
    str
        The variable's value, or :data:`UNAVAILABLE` when it is unset or
        blank. A blank variable is unset: reporting ``''`` would let a
        comparison read an unmeasured field as a measured empty one.
    """
    value = os.environ.get(name, "").strip()
    return value or UNAVAILABLE


def _processor_count() -> str:
    """Return the host's processor count as a decimal string.

    Returns
    -------
    str
        The count, or :data:`UNAVAILABLE` when the host does not report one.
    """
    count = os.cpu_count()
    return UNAVAILABLE if count is None else str(count)


def _log_directory() -> pathlib.Path | None:
    """Return the run's log directory, or ``None`` when it was not named.

    Returns
    -------
    pathlib.Path | None
        The directory the lane wrote this run's records into. ``unavailable``
        is a valid relative path, so it is refused explicitly: passing it on
        would have every reader look inside it and report the run's own
        records as unmeasured, which is a different finding from a run that
        wrote none.

    Examples
    --------
    >>> import os
    >>> os.environ.pop(LOG_DIRECTORY_ENV, None)
    >>> _log_directory() is None
    True
    """
    directory = _environment(LOG_DIRECTORY_ENV)
    return None if directory == UNAVAILABLE else pathlib.Path(directory)


def _pinned_version(distribution: str) -> str:
    """Return the exact version the locked toolchain project pins.

    Returns
    -------
    str
        The version after ``==`` in the manifest's dependency on
        *distribution*, or :data:`UNAVAILABLE` when the project cannot be read
        or does not pin it exactly.
    """
    try:
        project = load_project(TOOLCHAIN_PROJECT_DIRECTORY)
    except ToolchainReportError:
        return UNAVAILABLE
    for requirement in project.manifest.get("project", {}).get("dependencies", []):
        name, separator, version = requirement.partition("==")
        if separator and normalize_name(name.strip()) == normalize_name(distribution):
            return version.strip() or UNAVAILABLE
    return UNAVAILABLE


def _executed_harness(facts: cabc.Mapping[str, str]) -> dict[str, str]:
    """Return the harness versions the run's record measured.

    Returns
    -------
    dict[str, str]
        Recorded component to executed version, or a single unavailable entry
        when the run left no record. The versions live in a mapping rather
        than as one field each so a component added to the recorder reaches
        the fingerprint without widening the field tuple.
    """
    harness = {name: facts[name] for name in HARNESS_FIELDS if name in facts}
    return harness or {UNAVAILABLE: UNAVAILABLE}


def _ordered_list(items: tuple[str, ...] | None) -> list[str]:
    """Return *items* as a published list, or a single unavailable entry.

    Returns
    -------
    list[str]
        The items, or ``[UNAVAILABLE]`` when there were none to read. A list
        is used for both so a reader sees one shape whatever the run recorded.
    """
    return list(items) if items else [UNAVAILABLE]


def collect_fingerprint() -> dict[str, Fact]:
    """Collect the run's bounded comparison fingerprint.

    Returns
    -------
    dict[str, Fact]
        One value per :data:`FINGERPRINT_FIELDS` entry, with the collection
        pins, executed harness and image identities nested as mappings and the
        scenario inventory and image list published in order.

    Examples
    --------
    >>> fingerprint = collect_fingerprint()
    >>> sorted(fingerprint) == sorted(FINGERPRINT_FIELDS)
    True
    >>> "ansible.posix" in fingerprint["collection_pins"]
    True
    >>> render_fingerprint(fingerprint).splitlines()[0]
    '### Molecule environment fingerprint'
    """
    directory = _log_directory()
    facts = toolchain_facts(directory)
    images = _ordered_list(scenario_images())
    return {
        "run_id": _environment("GITHUB_RUN_ID"),
        "run_attempt": _environment("GITHUB_RUN_ATTEMPT"),
        "workflow": _environment("GITHUB_WORKFLOW"),
        "job": _environment("GITHUB_JOB"),
        "runner_os": _environment("RUNNER_OS"),
        "runner_arch": _environment("RUNNER_ARCH"),
        "runner_environment": _environment("RUNNER_ENVIRONMENT"),
        # The class the runtime probe recorded, not the label the job was
        # scheduled with: a fork build falls back to a GitHub-hosted runner,
        # and the two must not be described as the same shape.
        "runner_class": runner_class(directory) or UNAVAILABLE,
        "processor_count": _processor_count(),
        "worker_limit": _environment("MOLECULE_JOBS"),
        "molecule_driver": _environment("MOLECULE_DRIVER"),
        # Executed and pinned versions are separate fields on purpose. The gate
        # resolves `ansible-core` with no version, so the record has carried a
        # 2.21.5 execution beside a 2.20.5 job pin; a comparison that saw only
        # one of them would read two different instruments as the same.
        # Executed versions come only from the record the gate wrote. A probe
        # here would measure this reporting process, and publish its versions
        # as what the scenarios ran.
        "ansible_core_version": facts.get("ansible-core", UNAVAILABLE),
        "ansible_core_pin": (
            facts.get("ansible_core_pin") or _pinned_version("ansible-core")
        ),
        "python_version": facts.get("interpreter", UNAVAILABLE),
        "python_version_pin": _environment("PYTHON_VERSION"),
        "executed_harness": _executed_harness(facts),
        # Installed collection manifests describe the instrument that ran;
        # requirements are published separately so a mismatch stays visible.
        "collection_versions": collection_versions(directory),
        "collection_pins": collection_pins() or {UNAVAILABLE: UNAVAILABLE},
        # The run's own scenario inventory, in the scheduler's order, filtered
        # to the gate suffix, or the directory name when it is unset. Its
        # length is the scenario count and its
        # order is the schedule, which is what a reader needs to check that two
        # runs measured the same work.
        "scenario_inventory": _ordered_list(
            scenario_inventory(directory, os.environ.get("MOLECULE_INSTANCE_SUFFIX"))
        ),
        "scenario_images": images,
        # Tags are mutable names. The image ID identifies the exact content
        # Podman resolved; the registry digest is kept alongside it where the
        # runtime exposes one. A missing, malformed or stale sidecar cannot
        # establish that two scenario runs used the same images.
        "scenario_image_identities": read_image_identities(directory, images),
        # Resolved against the repository root, like the pins above it. A bare
        # `rev-parse` reads the working directory's repository: run from
        # outside a work tree it reports nothing, and run inside a different
        # one it reports that tree's commit. Either way the commit and the
        # pins would describe different trees, and a comparison would read a
        # changed pin as an unchanged one.
        "commit": run_first_line(
            ["git", "-C", str(REPOSITORY_ROOT), "rev-parse", "HEAD"], 30
        ),
        "default_branch": _environment("DEFAULT_BRANCH"),
    }


def _write_fingerprint(path: pathlib.Path, fingerprint: dict[str, Fact]) -> None:
    """Write *fingerprint* to *path*, reporting rather than raising a failure."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(fingerprint, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    except OSError as error:
        print(
            f"error: could not write the fingerprint to {path}: {error}",
            file=sys.stderr,
        )


def _parser() -> argparse.ArgumentParser:
    """Build the argument parser.

    Returns
    -------
    argparse.ArgumentParser
        The configured parser.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", default=None, help="Step summary to append to.")
    parser.add_argument(
        "--output",
        default=None,
        help="File the fingerprint is also written to, as a JSON object.",
    )
    return parser


def main(argv: cabc.Sequence[str] | None = None) -> int:
    """Print the fingerprint, publish it, and write it where asked.

    Returns
    -------
    int
        Zero. A fingerprint is evidence about a run, so a failure to collect
        or publish one reports itself but must never decide the run's status.
    """
    arguments = _parser().parse_args(argv)
    fingerprint = collect_fingerprint()
    report = render_fingerprint(fingerprint)
    print(report)
    summary_failure = append_markdown_summary(arguments.summary, report)
    if summary_failure is not None:
        print(f"error: {summary_failure}", file=sys.stderr)
    if arguments.output:
        _write_fingerprint(pathlib.Path(arguments.output), fingerprint)
    return 0


if __name__ == "__main__":  # pragma: no cover - module entry point
    raise SystemExit(main())
