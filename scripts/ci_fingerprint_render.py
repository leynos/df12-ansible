"""Render the fixed, ordered fields in a Molecule comparison fingerprint."""

from __future__ import annotations

import json
import typing as typ

from ci_run_records import UNAVAILABLE

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = ["FINGERPRINT_FIELDS", "Fact", "render_fingerprint"]

type ImageIdentities = dict[str, dict[str, str]]
type Fact = str | dict[str, str] | ImageIdentities | list[str]

# Field order is part of the retained comparison format: reviewers can diff
# two reports line by line, independent of JSON mapping insertion order.
FINGERPRINT_FIELDS: typ.Final[tuple[str, ...]] = (
    "run_id",
    "run_attempt",
    "workflow",
    "job",
    "runner_os",
    "runner_arch",
    "runner_environment",
    "runner_class",
    "processor_count",
    "worker_limit",
    "molecule_driver",
    "ansible_core_version",
    "ansible_core_pin",
    "python_version",
    "python_version_pin",
    "executed_harness",
    "collection_versions",
    "collection_pins",
    "scenario_inventory",
    "scenario_images",
    "scenario_image_identities",
    "commit",
    "default_branch",
)


def _field(name: str, value: Fact) -> str:
    """Render one field as a Markdown item with stable nested-map order.

    Returns
    -------
    str
        The stable Markdown list item for the fingerprint field.
    """
    rendered = json.dumps(value, sort_keys=True)
    return f"- `{name}`: `{rendered}`"


def render_fingerprint(fingerprint: cabc.Mapping[str, Fact]) -> str:
    """Render *fingerprint* as the summary section a run publishes.

    Parameters
    ----------
    fingerprint
        The bounded values collected for one scenario run.

    Returns
    -------
    str
        Markdown carrying each field as a list item, so two runs' sections
        can be compared line by line.
    """
    lines = ["### Molecule environment fingerprint", ""]
    lines += [
        _field(name, fingerprint.get(name, UNAVAILABLE)) for name in FINGERPRINT_FIELDS
    ]
    return "\n".join(lines) + "\n"
