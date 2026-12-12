"""Shared contracts for the packages RPM verification behaviour tests.

The constants here mirror the shipped scenario: the vector of names the verify
play requests, the variable it registers its observation under, and the task
names its assertion file declares. The observation builders reproduce the shape
a real ``ansible.builtin.package_facts`` registration has, so a test can supply
one without querying the host.
"""

from __future__ import annotations

import dataclasses
import json

OBSERVATION_RESULT = "packages_requested_dnf_tool_facts"
TOOLS = ("ncdu", "rpm-build", "tmt+provision-container")

TASK_FRESH_OBSERVATION = "Require a fresh RPM package observation"
TASK_RECORD_MAPPING = "Require a mapping of installed RPM records"
TASK_RECORD_SHAPE = "Require non-empty installed records for requested DNF tools"
TASK_MEMBERSHIP = "Assert requested DNF tools are installed"
ASSERTION_TASKS = (
    TASK_FRESH_OBSERVATION,
    TASK_RECORD_MAPPING,
    TASK_RECORD_SHAPE,
    TASK_MEMBERSHIP,
)

type RunnerEvent = dict[str, object]


@dataclasses.dataclass(frozen=True, slots=True)
class Omit:
    """Mark an observation the fixture must not define at all."""


OMIT = Omit()
# An observation must accept malformed shapes too: the assertions have to
# report a wrongly shaped result, not crash on it.
type Observation = dict[str, object] | str | list[object] | Omit


def package_record(
    name: str, version: str = "1.0", arch: str = "x86_64"
) -> dict[str, object]:
    """Return one installed-package record as the RPM backend reports it.

    Returns
    -------
    dict[str, object]
        The fields one ``ansible.builtin.package_facts`` record carries.
    """
    return {
        "name": name,
        "version": version,
        "release": "1.el10",
        "epoch": None,
        "arch": arch,
        "source": "rpm",
    }


def installed(*records: tuple[str, ...] | str) -> dict[str, object]:
    """Return a successful observation of the named packages.

    Parameters
    ----------
    records : tuple[str, ...] | str
        Package names, or ``(name, version, arch)`` tuples for a package with
        more than one installed record.

    Returns
    -------
    dict[str, object]
        A registration-shaped successful ``package_facts`` result.
    """
    packages: dict[str, list[dict[str, object]]] = {}
    for record in records:
        if isinstance(record, str):
            packages[record] = [package_record(record)]
            continue
        name, version, arch = record
        packages.setdefault(name, []).append(package_record(name, version, arch))
    return {"changed": False, "ansible_facts": {"packages": packages}}


CACHED_PACKAGES: dict[str, object] = {name: [package_record(name)] for name in TOOLS}


def _seed_cached_packages() -> str:
    """Return YAML that publishes a stale package fact on the host.

    The trailing assertion is what makes the negative controls meaningful: if
    the seeded fact never landed in ``ansible_facts.packages``, a later test
    could pass without ever exercising the stale-cache path.

    Returns
    -------
    str
        YAML tasks that seed the cache and confirm it is visible.
    """
    return (
        "- name: Seed a cached package fact from an earlier observation\n"
        "  df12.packagesfix.seed_package_facts:\n"
        f"    packages: {json.dumps(CACHED_PACKAGES)}\n"
        "- name: Require the seeded cache to be visible as a host fact\n"
        "  ansible.builtin.assert:\n"
        "    that:\n"
        "      - ansible_facts.packages is mapping\n"
        f"      - ansible_facts.packages | length == {len(CACHED_PACKAGES)}\n"
        "    fail_msg: the fixture must leave a complete cache behind\n"
    )


def empty_cache_preamble() -> str:
    """Return YAML that publishes an empty package fact cache.

    The cache must be visible as a host fact or the test could pass without
    exercising the fresh result winning over a cached one.

    Returns
    -------
    str
        YAML tasks that seed an empty cache and confirm it is visible.
    """
    return (
        "- name: Seed an empty package fact cache\n"
        "  df12.packagesfix.seed_package_facts:\n"
        "    packages: {}\n"
        "- name: Require the seeded cache to be visible as a host fact\n"
        "  ansible.builtin.assert:\n"
        "    that:\n"
        "      - ansible_facts.packages is mapping\n"
        "      - ansible_facts.packages | length == 0\n"
        "    fail_msg: the fixture must leave an empty cache behind\n"
    )


def skipped_query_preamble() -> str:
    """Return YAML seeding a cache and genuinely skipping the fresh query.

    Returns
    -------
    str
        YAML tasks that leave the observation registered as skipped.
    """
    return _seed_cached_packages() + (
        "- name: Skip the fresh package observation\n"
        "  ansible.builtin.package_facts:\n"
        "    manager:\n"
        "      - rpm\n"
        "    strategy: first\n"
        f"  register: {OBSERVATION_RESULT}\n"
        "  when: false\n"
    )


def failed_query_preamble() -> str:
    """Return YAML seeding a cache and genuinely failing the fresh query.

    An unknown manager name fails inside the real module before it touches any
    interpreter's RPM binding, so the failure is deterministic on every host.

    Returns
    -------
    str
        YAML tasks that leave the observation registered as failed.
    """
    return _seed_cached_packages() + (
        "- name: Fail the fresh package observation\n"
        "  ansible.builtin.package_facts:\n"
        "    manager:\n"
        "      - not-a-package-manager\n"
        "    strategy: first\n"
        f"  register: {OBSERVATION_RESULT}\n"
        "  ignore_errors: true\n"
    )


def event_task_name(event: RunnerEvent) -> str:
    """Read the task name from a runner event when present.

    Returns
    -------
    str
        The Ansible task name, or an empty string for other events.
    """
    match event:
        case {"event_data": {"task": str() as task_name}}:
            return task_name
        case _:
            return ""


def event_text(event: RunnerEvent) -> str:
    """Read an Ansible message for diagnostic assertions.

    Returns
    -------
    str
        The raw task message, or a serialized event result when absent.
    """
    match event:
        case {"event_data": {"res": {"msg": str() as message}}}:
            return message
        case {"event_data": {"res": dict() as result}}:
            return json.dumps(result, default=str)
        case {"event_data": {"msg": str() as message}}:
            return message
        case _:
            return json.dumps(event, default=str)
