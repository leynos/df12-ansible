"""The records a completed gate run leaves in its log directory.

The fingerprint reads the run's own records before it asks anything of the
reporting process, so a test that wants a deterministic fingerprint has to
supply records rather than depend on what happens to be installed where the
suite runs. This module writes that fixture once so the cases that need one
agree on it.

The values are the ones an observed run left behind: an `ansible-core` that
resolved to a version other than the job's pin, the harness versions that
shipped beside it, and a bounded scenario schedule. Using real values keeps the
assertions evidence rather than restatement.
"""

from __future__ import annotations

import json
import pathlib
import tomllib
import typing as typ

import yaml
from molecule_scenario_telemetry_retention import TELEMETRY_FILE_NAME
from molecule_toolchain_record import RECORD_NAME as TOOLCHAIN_RECORD_NAME
from podman_runtime_context import RUNTIME_RECORD_NAME

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

from ci_image_identity import IMAGE_IDENTITIES_FILENAME

# The run suffix the fixture claims, which is the trace the scheduler stamps on
# its telemetry and the name of the log directory the records sit in.
# The repository whose manifests the readers below parse on their own, without
# the inventory and fingerprint code a case is checking.
REPOSITORY: typ.Final[pathlib.Path] = pathlib.Path(__file__).resolve().parents[2]

RUN_SUFFIX: typ.Final[str] = "ci-38210798377-2"
# The toolchain record one completed run wrote.
RECORDED_TOOLCHAIN: typ.Final[dict[str, object]] = {
    "ansible-core": "2.21.5",
    "ansible_core_pin": "2.20.5",
    "containers_podman": "1.20.1",
    "collection_versions": {
        "ansible.posix": "2.2.0",
        "community.general": "12.6.1",
        "containers.podman": "1.20.1",
    },
    "interpreter": "3.12.15",
    "molecule": "26.10.0",
    "molecule-plugins": "26.10.12",
    "podman_connection_plugin": True,
}
# The scheduler's record of the two scenarios that run scheduled.
SCHEDULED: typ.Final[tuple[str, ...]] = ("agent_tools", "uv_tools")


def write_image_identity_record(directory: Path, images: cabc.Sequence[str]) -> Path:
    """Write bounded deterministic image IDs and digests beside a test run.

    Parameters
    ----------
    directory
        The retained log directory that holds the fingerprint's source files.
    images
        The image references the record claims to describe.

    Returns
    -------
    Path
        The identity record written under *directory*.
    """
    records = {
        image: {
            "id": f"{index + 1:064x}",
            "digest": f"sha256:{index + 1:064x}",
        }
        for index, image in enumerate(images)
    }
    path = directory / IMAGE_IDENTITIES_FILENAME
    path.write_text(
        json.dumps({"schema_version": 1, "images": records}, sort_keys=True),
        encoding="utf-8",
    )
    return path


def write_recorded_run(parent: Path) -> Path:
    """Write the records a completed gate run leaves behind, under `parent`.

    Parameters
    ----------
    parent
        The directory the run's own log directory is created in.

    Returns
    -------
    Path
        The log directory, named with :data:`RUN_SUFFIX` so the scenario
        reader's trace filter matches the records written inside it.

    Examples
    --------
    >>> import pathlib, tempfile
    >>> with tempfile.TemporaryDirectory() as parent:
    ...     run = write_recorded_run(pathlib.Path(parent))
    ...     sorted(path.name for path in run.iterdir())
    ['podman-runtime.json', 'scheduler-telemetry.jsonl', 'toolchain.json']
    """
    run = parent / RUN_SUFFIX
    run.mkdir()
    (run / TOOLCHAIN_RECORD_NAME).write_text(
        json.dumps(RECORDED_TOOLCHAIN), encoding="utf-8"
    )
    (run / RUNTIME_RECORD_NAME).write_text(
        json.dumps({"runner": "ubicloud-standard-2", "rootless": True}),
        encoding="utf-8",
    )
    records = [
        {
            "event": "start",
            "operation": "scenario.process",
            "ordinal": ordinal,
            "scenario": scenario,
            "trace": RUN_SUFFIX,
        }
        for ordinal, scenario in enumerate(SCHEDULED)
    ]
    (run / TELEMETRY_FILE_NAME).write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )
    return run


def manifest_core_pin() -> str:
    """Return the ``ansible-core`` pin the locked Molecule project declares.

    Returns
    -------
    str
        The version after ``==`` in ``tools/molecule/pyproject.toml``.

    Raises
    ------
    ValueError
        When the manifest does not pin ``ansible-core`` exactly once.
    """
    manifest = tomllib.loads(
        (REPOSITORY / "tools" / "molecule" / "pyproject.toml").read_text(
            encoding="utf-8"
        )
    )
    pins = [
        requirement.partition("==")[2]
        for requirement in manifest["project"]["dependencies"]
        if requirement.partition("==")[0].strip() == "ansible-core"
    ]
    if len(pins) != 1:
        message = "the locked project must pin ansible-core exactly once"
        raise ValueError(message)
    return pins[0]


def requirements_pins() -> dict[str, str]:
    """Return the collection pins ``ansible/requirements.yml`` declares.

    Returns
    -------
    dict[str, str]
        Collection name to pinned version, parsed with a YAML loader rather
        than the inventory reader the fingerprint uses.
    """
    document = yaml.safe_load(
        (REPOSITORY / "ansible" / "requirements.yml").read_text(encoding="utf-8")
    )
    return {entry["name"]: str(entry["version"]) for entry in document["collections"]}
