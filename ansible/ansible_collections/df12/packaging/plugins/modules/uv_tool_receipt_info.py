#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Read the ``uv-receipt.toml`` of several uv tools in one run.

A role that has to decide, per tool, whether the recorded install source is
acceptable used to ``stat`` and then ``slurp`` each receipt, which costs two
remote dispatches per tool. This information module answers for every named
tool at once. It reads and reports; the decision about what a receipt means
stays with the caller.

Example playbook task::

    - name: Read legacy receipts
      df12.packaging.uv_tool_receipt_info:
        tool_dir: /root/.local/share/uv/tools
        tools: [git-donkey, lading, nixie]
      register: receipts
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule

DOCUMENTATION = r"""
---
module: uv_tool_receipt_info
short_description: Read uv tool receipts
version_added: "1.0.0"
description:
  - Report whether each named uv tool has a C(uv-receipt.toml) and return its
    text, in one run.
  - Read-only. The module changes nothing, in normal and check mode alike.
  - A missing tool directory or receipt is reported as C(exists=false), not as
    a failure. A receipt that exists but cannot be read fails the run, because
    a caller that treated it as missing would replace a healthy tool.
options:
  tool_dir:
    description:
      - The uv tool directory, as reported by C(uv tool dir).
    type: path
    required: true
  tools:
    description:
      - Names of the tools whose receipts to read.
      - Each name must be a single path component.
    type: list
    elements: str
    required: true
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Read the receipts of the migrated tools
  df12.packaging.uv_tool_receipt_info:
    tool_dir: "{{ uv_tools_directory.stdout }}"
    tools:
      - git-donkey
      - lading
  register: uv_receipts

- name: Find tools installed from Git
  ansible.builtin.set_fact:
    git_tools: >-
      {{ uv_receipts.receipts | selectattr('exists')
         | selectattr('content', 'search', 'git = ')
         | map(attribute='name') | list }}
"""

RETURN = r"""
changed:
  description: Always false; the module only reads.
  returned: always
  type: bool
receipts:
  description: One entry per requested tool, in request order.
  returned: always
  type: list
  elements: dict
  contains:
    name:
      description: Tool name.
      type: str
    exists:
      description: Whether the tool has a receipt.
      type: bool
    content:
      description:
        - Receipt text decoded as UTF-8, with undecodable bytes replaced.
        - Empty when the receipt does not exist.
      type: str
"""

RECEIPT_NAME = "uv-receipt.toml"


def invalid_names(names: list[str]) -> list[str]:
    """Return the names that are not a single, non-empty path component.

    Returns
    -------
    list[str]
        The offending names, in request order.
    """
    return [
        name
        for name in names
        if not name or name in {".", ".."} or "/" in name or "\0" in name
    ]


def read_receipt(tool_dir: Path, name: str) -> dict[str, object]:
    """Return one tool's receipt observation.

    A receipt that exists but cannot be read raises ``OSError`` to the caller,
    which fails the run rather than reporting the tool as missing.

    Returns
    -------
    dict[str, object]
        The tool's ``name``, whether the receipt ``exists`` and its ``content``.
    """
    path = tool_dir / name / RECEIPT_NAME
    try:
        raw = path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return {"name": name, "exists": False, "content": ""}
    return {
        "name": name,
        "exists": True,
        "content": raw.decode("utf-8", errors="replace"),
    }


def main() -> None:
    """Read every requested receipt and exit with one observation per tool."""
    module = AnsibleModule(
        argument_spec={
            "tool_dir": {"type": "path", "required": True},
            "tools": {"type": "list", "elements": "str", "required": True},
        },
        supports_check_mode=True,
    )
    tool_dir = Path(typ.cast("str", module.params["tool_dir"]))
    names: list[str] = module.params["tools"]
    bad = invalid_names(names)
    if bad:
        module.fail_json(msg=f"tools must be single path components, got {bad!r}")
    receipts: list[dict[str, object]] = []
    for name in names:
        try:
            receipts.append(read_receipt(tool_dir, name))
        except OSError as exc:
            module.fail_json(
                msg=f"Cannot read the uv receipt of {name}: {exc}",
                receipts=receipts,
            )
    module.exit_json(changed=False, receipts=receipts)


if __name__ == "__main__":
    main()
