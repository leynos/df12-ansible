#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Observe the container's systemd parser for a vector of probe cases.

This container-only fixture validates a structured case vector before any side
effect, writes one mode-``0600`` unit per case into a private mode-``0700``
directory, and runs the real ``systemd-analyze --system verify`` once per case.

The observations are evidence, not verdicts: the expected outcome and its
comparison with the role's grammar belong to the calling playbook, so
production validation cannot become its own oracle. A rejected directive can
still exit zero, so observations carry stderr as well as the return code.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses as dc
import functools
import re
import shutil
import sys
import tempfile
import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule

ERROR_PREFIX = "[codegraph-quota-parser]"
_CASE_KEYS = frozenset({"id", "directives"})
_DIRECTIVE_KEYS = frozenset({"name", "value"})
_CASE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_VERSION = re.compile(r"systemd\s+(\d+)")
# Only characters that could split the unit or reach a parser option are out.
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")
_MAX_VALUE_LENGTH = 256
_C_LOCALE = {"LC_ALL": "C", "LANG": "C"}
# One family per probe unit, in the canonical order the unit file must carry.
_ALLOWED_DIRECTIVES: dict[str, tuple[str, ...]] = {"quota": ("CPUQuota",)}
_ALLOWED_DIRECTIVES["memory"] = ("MemoryHigh", "MemoryMax", "MemorySwapMax")
_ALLOWED_NAMES = frozenset(n for names in _ALLOWED_DIRECTIVES.values() for n in names)

DOCUMENTATION = r"""
---
module: codegraph_quota_parser_info
short_description: Observe systemd parser outcomes for structured probe cases
version_added: "1.0.0"
description:
  - Run the real system-scope systemd parser against one generated unit file
    per requested case and return what the parser reported.
  - This is a container-only fixture interface for the
    C(rocky10-codegraph-daemon) Molecule scenario; no role installs it.
  - Cases are validated before any filesystem change, the probe directory is
    reclaimed in every outcome, and check mode observes without a change.
  - The module returns observations, not verdicts. The calling playbook owns
    the expected outcome and the comparison with the role's grammar.
options:
  cases:
    description:
      - Ordered vector of named cases. Each has a unique C(id) matching
        C([a-z0-9][a-z0-9-]{0,63}) and an ordered C(directives) vector.
      - Directives are C(CPUQuota); or C(MemoryHigh), C(MemoryMax) and
        C(MemorySwapMax) in that order, any subset; a case carries one family
        only, each directive once.
      - Values pass through unchanged, so deliberately invalid grammar is
        preserved. A value is 1-256 characters with no control characters,
        surrounding whitespace or trailing backslash, each of which would
        add or join a unit-file line.
    type: list
    elements: dict
    required: true
  required_parser_version:
    description:
      - Exact systemd major version the scenario expects, such as C(257).
        Another major fails before any probe state exists.
    type: str
    required: true
author:
  - df12 project contributors
"""

EXAMPLES = r"""
- codegraph_quota_parser_info:
    cases: [{id: default, directives: [{name: CPUQuota, value: '400%'}]}]
    required_parser_version: '257'
"""

RETURN = r"""
changed:
  description: Always C(false); no managed state is modified.
  returned: always
  type: bool
check_mode:
  description: Whether the module ran in check mode.
  returned: always
  type: bool
parser:
  description: The parser used, with its C(path) and C(version).
  returned: success
  type: dict
probe_directory:
  description: The private temporary directory created and reclaimed.
  returned: success
  type: str
observations:
  description: One entry per case, in submitted order, with C(id), C(family),
    C(unit), C(directives), C(argv), C(returncode), C(stdout) and C(stderr).
  returned: success
  type: list
  elements: dict
"""

type Runner = cabc.Callable[[cabc.Sequence[str]], tuple[int, str, str]]


class ProbeError(Exception):
    """Report an invalid request, unusable parser or failed probe cleanup."""

    def __init__(self, message: str) -> None:
        """Store *message* and start with no collected observations."""
        super().__init__(message)
        self.observations: list[dict[str, object]] = []


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class ParserCase:
    """One validated parser case and its ordered directives."""

    case_id: str
    family: str
    directives: tuple[tuple[str, str], ...]

    @property
    def unit_name(self) -> str:
        """Safe generated unit filename."""
        return f"{self.family}-{self.case_id}.service"

    def unit_content(self) -> str:
        """Return the exact probe unit content, ending in one newline.

        Returns
        -------
        str
        """
        directives = [f"{name}={value}" for name, value in self.directives]
        return "\n".join(["[Service]", "ExecStart=/bin/true", *directives]) + "\n"


def _fail(message: str, cause: BaseException | None = None) -> typ.NoReturn:
    """Raise a probe failure carrying *message*.

    Raises
    ------
    ProbeError
    """
    raise ProbeError(message) from cause


def _mapping(value: object, expected: frozenset[str], where: str) -> dict[str, object]:
    """Return *value* as a mapping with exactly *expected* keys.

    Returns
    -------
    dict[str, object]
    """
    if not isinstance(value, dict):
        _fail(f"{ERROR_PREFIX} {where}: must be a mapping")
    mapping = typ.cast("dict[str, object]", value)
    if set(mapping) != expected:
        _fail(
            f"{ERROR_PREFIX} {where}: keys must be {sorted(expected)}, "
            f"got {sorted(set(mapping))}"
        )
    return mapping


def _directive(entry: object, where: str) -> tuple[str, str]:
    """Return one validated ``(name, value)`` directive.

    Returns
    -------
    tuple[str, str]
    """
    mapping = _mapping(entry, _DIRECTIVE_KEYS, where)
    name, value = mapping["name"], mapping["value"]
    if not isinstance(name, str):
        _fail(f"{ERROR_PREFIX} {where}.name: must be one of {sorted(_ALLOWED_NAMES)}")
    if name not in _ALLOWED_NAMES:
        _fail(f"{ERROR_PREFIX} {where}.name: must be one of {sorted(_ALLOWED_NAMES)}")
    if not isinstance(value, str):
        _fail(f"{ERROR_PREFIX} {where}.value: must be a string")
    if not 0 < len(value) <= _MAX_VALUE_LENGTH:
        _fail(f"{ERROR_PREFIX} {where}.value: must be 1-{_MAX_VALUE_LENGTH} characters")
    if _CONTROL_CHARACTERS.search(value) is not None:
        _fail(f"{ERROR_PREFIX} {where}.value: must not contain control characters")
    if value != value.strip():
        _fail(f"{ERROR_PREFIX} {where}.value: must not have surrounding whitespace")
    if value.endswith("\\"):
        _fail(f"{ERROR_PREFIX} {where}.value: must not end with a continuation")
    return name, value


def _case(entry: object, index: int, seen: dict[str, int]) -> ParserCase:
    """Return one validated case, rejecting unsafe or repeated input.

    Returns
    -------
    ParserCase
    """
    where = f"cases[{index}]"
    mapping = _mapping(entry, _CASE_KEYS, where)
    case_id = mapping["id"]
    if not isinstance(case_id, str) or _CASE_ID.fullmatch(case_id) is None:
        _fail(f"{ERROR_PREFIX} {where}.id: must match {_CASE_ID.pattern}")
    if case_id in seen:
        _fail(f"{ERROR_PREFIX} {where}.id: already used at cases[{seen[case_id]}]")
    seen[case_id] = index
    return _grouped(mapping, case_id, where)


def _grouped(mapping: dict[str, object], case_id: str, where: str) -> ParserCase:
    """Return the case *case_id* carries, once its directives are validated.

    Returns
    -------
    ParserCase
    """
    raw = mapping["directives"]
    if not isinstance(raw, list) or not raw:
        _fail(f"{ERROR_PREFIX} {where}.directives: must be a non-empty list")
    directives = tuple(
        _directive(item, f"{where}.directives[{position}]")
        for position, item in enumerate(raw)
    )
    family = "quota" if directives[0][0] == "CPUQuota" else "memory"
    allowed = _ALLOWED_DIRECTIVES[family]
    if {name for name, _ in directives} - set(allowed):
        _fail(f"{ERROR_PREFIX} {where}.directives: must all belong to one family")
    positions = [allowed.index(name) for name, _ in directives]
    if positions != sorted(set(positions)):
        _fail(
            f"{ERROR_PREFIX} {where}.directives: must appear once each, "
            f"in {list(allowed)}"
        )
    return ParserCase(case_id=case_id, family=family, directives=directives)


def validate_cases(cases: object) -> tuple[ParserCase, ...]:
    """Validate the complete case vector before any probe side effect.

    Parameters
    ----------
    cases
        Raw ``cases`` argument from the playbook.

    Returns
    -------
    tuple[ParserCase, ...]
        Validated cases in request order, or a raised ``ProbeError``.
    """
    if not isinstance(cases, list) or not cases:
        _fail(f"{ERROR_PREFIX} cases: must be a non-empty list")
    seen: dict[str, int] = {}
    return tuple(_case(entry, index, seen) for index, entry in enumerate(cases))


def _runner(module: AnsibleModule) -> Runner:
    """Return the process boundary used for every parser invocation.

    Returns
    -------
    Runner
    """
    boundary = functools.partial(
        module.run_command,
        check_rc=False,
        handle_exceptions=False,
        environ_update=_C_LOCALE,
    )
    return typ.cast("Runner", boundary)


def _version(runner: Runner, binary: str) -> str:
    """Return the parser's major version, failing if it cannot be read.

    Returns
    -------
    str
    """
    try:
        returncode, stdout, stderr = runner([binary, "--version"])
    except OSError as exc:
        _fail(f"{ERROR_PREFIX} could not run {binary} --version: {exc}", exc)
    if returncode != 0:
        _fail(f"{ERROR_PREFIX} {binary} --version exited {returncode}: {stderr}")
    if (match := _VERSION.search(stdout)) is None:
        _fail(f"{ERROR_PREFIX} {binary} --version reported no version: {stdout!r}")
    return match.group(1)


def _observe_cases(
    runner: Runner, binary: str, cases: cabc.Sequence[ParserCase]
) -> tuple[list[dict[str, object]], Path]:
    """Run every case inside one reclaimed, container-owned probe directory.

    Returns
    -------
    tuple[list[dict[str, object]], Path]

    Raises
    ------
    ProbeError
        Raised when probing, writing a unit or reclaiming the directory fails.
    """
    try:
        directory = Path(tempfile.mkdtemp(prefix="codegraph-quota-parser-"))
    except OSError as exc:
        _fail(f"{ERROR_PREFIX} could not create a probe directory: {exc}", exc)
    observations: list[dict[str, object]] = []
    try:
        directory.chmod(0o700)
        for case in cases:
            unit_path = directory / case.unit_name
            unit_path.write_text(case.unit_content(), encoding="utf-8")
            unit_path.chmod(0o600)
            argv = [binary, "--system", "verify", str(unit_path)]
            returncode, stdout, stderr = runner(argv)
            observations.append({
                "id": case.case_id,
                "family": case.family,
                "unit": case.unit_name,
                "directives": [{"name": n, "value": v} for n, v in case.directives],
                "argv": argv,
                "returncode": returncode,
                "stdout": stdout,
                "stderr": stderr,
            })
    except ProbeError as exc:
        exc.observations = observations
        raise
    except OSError as exc:
        failure = ProbeError(
            f"{ERROR_PREFIX} probe failed after {len(observations)} of "
            f"{len(cases)} cases: {exc}"
        )
        failure.observations = observations
        raise failure from exc
    finally:
        # Name the exception already leaving the block: cleanup must not discard it.
        active = sys.exc_info()[1]
        try:
            shutil.rmtree(directory)
        except OSError as exc:
            broken = "" if active is None else f"{active}; additionally "
            failure = ProbeError(
                f"{broken}{ERROR_PREFIX} could not remove {directory}: {exc}"
            )
            failure.observations = observations
            raise failure from active
    return observations, directory


def main() -> None:
    """Run the Ansible module entrypoint."""
    module = AnsibleModule(
        argument_spec={
            "cases": {"type": "list", "elements": "dict", "required": True},
            "required_parser_version": {"type": "str", "required": True},
        },
        supports_check_mode=True,
    )
    try:
        cases = validate_cases(module.params["cases"])
        required = typ.cast("str", module.params["required_parser_version"])
        binary = module.get_bin_path("systemd-analyze", required=False)
        if binary is None:
            _fail(f"{ERROR_PREFIX} systemd-analyze is not available on the target")
        runner = _runner(module)
        version = _version(runner, binary)
        if version != required:
            _fail(
                f"{ERROR_PREFIX} the target parser is systemd {version}, but "
                f"this scenario requires {required}"
            )
        observations, directory = _observe_cases(runner, binary, cases)
    except ProbeError as exc:
        module.fail_json(msg=str(exc), observations=exc.observations)
        return
    module.exit_json(
        changed=False,
        check_mode=module.check_mode,
        parser={"path": binary, "version": version},
        probe_directory=str(directory),
        observations=observations,
    )


if __name__ == "__main__":
    main()
