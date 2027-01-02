#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Hand compiler-wrapper settings over to admission, and give them back.

This module records each managed setting's value before its first takeover,
refuses to displace an unknown wrapper, and returns the edits the caller must
apply. With ``state=present`` it also retires recorded settings omitted from the
managed list: it returns edits that restore their earlier values and retains
those entries until a finishing call confirms the edits. With ``state=absent``
it restores all recorded values and deletes the record once nothing remains
displaced. It writes no configuration file itself, so callers keep one
structured-file module per format as the only writer of each file.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    wrapper_files as files,
)
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    wrapper_handover as handover,
)
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    wrapper_values as values,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

DOCUMENTATION = r"""
---
module: compiler_wrappers
short_description: Hand compiler-wrapper settings over to admission and back
version_added: "0.1.0"
description:
  - Plans taking over settings such as Cargo's C(build.rustc-wrapper) or an
    agent's C(env.RUSTC_WRAPPER), recording each setting's earlier value the
    first time it is taken over.
  - Refuses the whole takeover if any setting holds a value that is neither
    absent, already managed, nor listed in its O(settings[].replaceable).
  - Returns the edits to apply in RV(changes); apply them with a structured
    TOML or JSON module. This module changes only its own record.
  - With O(state=present), restores recorded settings omitted from the managed
    list. Apply those edits and run the module again to finish retirement. If
    an omitted setting changed after takeover, it is left unchanged and warned
    about.
  - With O(state=absent), returns the edits that restore the recorded values
    and, once nothing remains displaced, deletes the record. Run it again
    after applying the edits to finish.
options:
  state:
    description:
      - C(present) to take the settings over, C(absent) to give them back.
    type: str
    choices: [present, absent]
    default: present
  record:
    description:
      - The file that records values from before the takeover.
    type: path
    required: true
  settings:
    description:
      - The settings to take over. Ignored when O(state=absent), which works
        from the record alone.
    type: list
    elements: dict
    default: []
    suboptions:
      path:
        description: The configuration file.
        type: path
        required: true
      format:
        description: The file's format.
        type: str
        choices: [toml, json]
        required: true
      key:
        description: Dot-separated key path; escape a literal dot as C(\.).
        type: str
        required: true
      value:
        description: The value to install.
        type: str
        required: true
      replaceable:
        description: Earlier values the takeover may replace.
        type: list
        elements: str
        default: []
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Plan the takeover of Cargo's wrapper keys
  df12.buildlimits.compiler_wrappers:
    record: ~/.local/state/buildlimits/wrapper-handover.json
    settings:
      - path: ~/.cargo/config.toml
        format: toml
        key: build.rustc-wrapper
        value: /home/dev/.local/bin/build-limits-rustc
        replaceable: [/home/dev/.local/bin/notdeadyet, sccache]
  register: handover

- name: Apply the planned TOML edits
  df12.agent_configs.toml_file:
    path: "{{ item.path }}"
    key: "{{ item.key }}"
    value: "{{ item.value }}"
    state: "{{ item.state }}"
  loop: "{{ handover.changes | selectattr('format', 'equalto', 'toml') }}"
"""

RETURN = r"""
changes:
  description: Edits to apply, in order.
  returned: always
  type: list
  elements: dict
  contains:
    path:
      description: The configuration file.
      type: str
    format:
      description: C(toml) or C(json).
      type: str
    key:
      description: The key path.
      type: str
    state:
      description: C(present) to set RV(changes[].value), C(absent) to remove the key.
      type: str
    value:
      description: The value to set, or null.
      type: str
    environment_text:
      description:
        - Whether the value is an environment value, under C(env) or
          C(shell_environment_policy.set), that the caller must write as text.
          Pass such a value through a bare C(string) filter, or Ansible turns a
          text such as C(True) into a boolean.
      type: bool
complete:
  description:
    - Whether restoration is finished. With O(state=present), this is false
      while an omitted recorded setting still needs a restoration edit or the
      repair of a converted value. With O(state=absent), it is false while any
      such edit remains. In
      check mode this describes the planned result; no record is written or
      removed. A non-check-mode O(state=absent) call removes the record when
      this is true.
  returned: always
  type: bool
record:
  description: The record's entries after this run.
  returned: always
  type: list
  elements: dict
"""


def settings_from(params: list[dict[str, typ.Any]]) -> list[handover.Setting]:
    """Build settings from the module's parameters.

    Parameters
    ----------
    params : list[dict[str, Any]]
        The ``settings`` option.

    Returns
    -------
    list[handover.Setting]
        The settings, with ``~`` expanded in each path.

    Raises
    ------
    HandoverError
        If two settings name the same key in the same file.
    """
    settings = [
        handover.Setting(
            path=str(Path(item["path"]).expanduser()),
            format=item["format"],
            key=item["key"],
            value=item["value"],
            replaceable=tuple(item.get("replaceable") or ()),
        )
        for item in params
    ]
    addresses = [setting.address for setting in settings]
    if len(set(addresses)) != len(addresses):
        msg = "each key may appear only once per file"
        raise handover.HandoverError(msg)
    return settings


def run(module: AnsibleModule) -> dict[str, typ.Any]:
    """Plan the handover and update the record.

    Parameters
    ----------
    module : AnsibleModule
        The running module.

    Returns
    -------
    dict[str, Any]
        The module's return values.
    """
    record_path = Path(module.params["record"]).expanduser()
    record = files.load_record(str(record_path))
    if module.params["state"] == "present":
        outcome = _take_over(module, record_path, record)
    else:
        outcome = _give_back(module, record_path, record)
    return {
        "changed": outcome.record_changed,
        "changes": [_as_result(change) for change in outcome.changes],
        "complete": outcome.complete,
        "record": [dc.asdict(entry) for entry in outcome.entries],
    }


def _as_result(change: handover.Change) -> dict[str, typ.Any]:
    """Return one change as the module reports it.

    Returns
    -------
    dict[str, Any]
        The change, marked when its value must be written as text.
    """
    marked = handover.writes_as_text(change.key, change.value)
    return dc.asdict(change) | {"environment_text": marked}


@dc.dataclass(frozen=True, slots=True)
class Outcome:
    """What one run planned and did to the record.

    Attributes
    ----------
    changes : list[handover.Change]
        Edits for the caller to apply.
    entries : list[handover.Entry]
        The record after the run.
    record_changed : bool
        Whether the run wrote or removed the record, or would in check mode.
    complete : bool
        Whether the handover in this direction is finished.
    """

    changes: list[handover.Change]
    entries: list[handover.Entry]
    record_changed: bool
    complete: bool


def _read_all(
    targets: cabc.Sequence[handover.Setting | handover.Entry],
    record: cabc.Sequence[handover.Entry],
) -> handover.Current:
    """Read every target, knowing what the record says was written.

    A supplied format wins over a recorded one: each address is read once, as
    the first target naming it describes it, and a takeover lists the supplied
    settings ahead of the record.

    Returns
    -------
    handover.Current
        What each file holds, by address.
    """
    written = {entry.address: entry.managed for entry in record}
    current: dict[tuple[str, str], handover.Reading] = {}
    for target in targets:
        if target.address not in current:
            node = files.read_current(target.path, target.format, target.key)
            current[target.address] = values.reading_of(
                node, written.get(target.address), target.address
            )
    return current


def _take_over(
    module: AnsibleModule, record_path: Path, record: list[handover.Entry]
) -> Outcome:
    """Plan the takeover and record the settings' earlier values.

    Returns
    -------
    Outcome
        The planned edits and the new record.
    """
    settings = settings_from(module.params["settings"])
    current = _read_all([*settings, *record], record)
    entries, changes, warnings, complete = handover.plan_takeover(
        settings, current, record
    )
    for warning in warnings:
        module.warn(warning)
    record_changed = entries != record
    if record_changed and not module.check_mode:
        files.save_record(str(record_path), entries)
    return Outcome(changes, entries, record_changed, complete)


def _give_back(
    module: AnsibleModule, record_path: Path, record: list[handover.Entry]
) -> Outcome:
    """Plan restoring the recorded values; remove the record once done.

    Returns
    -------
    Outcome
        The planned edits and what is left of the record.
    """
    current = _read_all(record, record)
    changes, warnings = handover.plan_restore(record, current)
    for warning in warnings:
        module.warn(warning)
    complete = not changes
    record_changed = complete and bool(record)
    if record_changed and not module.check_mode:
        record_path.unlink()
    return Outcome(changes, [] if complete else record, record_changed, complete)


def main() -> None:
    """Run the module."""
    module = AnsibleModule(
        argument_spec={
            "state": {
                "type": "str",
                "choices": ["present", "absent"],
                "default": "present",
            },
            "record": {"type": "path", "required": True},
            "settings": {
                "type": "list",
                "elements": "dict",
                "default": [],
                "options": {
                    "path": {"type": "path", "required": True},
                    "format": {
                        "type": "str",
                        "choices": list(handover.FORMATS),
                        "required": True,
                    },
                    "key": {"type": "str", "required": True, "no_log": False},
                    "value": {"type": "str", "required": True},
                    "replaceable": {"type": "list", "elements": "str", "default": []},
                },
            },
        },
        supports_check_mode=True,
    )
    try:
        module.exit_json(**run(module))
    except handover.HandoverError as error:
        module.fail_json(msg=str(error))


if __name__ == "__main__":
    main()
