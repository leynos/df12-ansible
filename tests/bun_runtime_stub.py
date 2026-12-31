"""Provide the stand-in ``bun_global`` module the Bun runtime test installs."""

from __future__ import annotations

import typing as typ

# The role names the real module in full, so the test points its copy of the
# tasks here instead; the stub accepts the same arguments and never changes.
BUN_GLOBAL_STUB: typ.Final = """#!/usr/bin/python
from ansible.module_utils.basic import AnsibleModule

module = AnsibleModule(
    argument_spec={
        'packages': {'type': 'list', 'elements': 'dict'},
        'bun_path': {'type': 'str', 'required': True},
        'global_bin_dir': {'type': 'str'},
        'spec': {'type': 'str'},
        'version': {'type': 'str'},
        'trust_postinstall': {'type': 'bool'},
    },
    supports_check_mode=True,
)
module.exit_json(changed=False)
"""
