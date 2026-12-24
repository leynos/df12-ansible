#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Provide a Scaleway block storage volume attached to an instance.

``community.general`` cannot create or attach a volume of Scaleway's Block
Storage API. This file maps Ansible's parameters and HTTP client onto
``module_utils/block_storage.py``, which holds the policy, and
``module_utils/scaleway_volumes.py``, which knows the API.
"""

from __future__ import annotations

import json
import typing as typ

from ansible.module_utils.basic import AnsibleModule, env_fallback
from ansible.module_utils.urls import fetch_url
from ansible_collections.df12.scaleway.plugins.module_utils import block_storage
from ansible_collections.df12.scaleway.plugins.module_utils.scaleway_volumes import (
    Json,
    ScalewayVolumes,
    Send,
    device_path,
)

DOCUMENTATION = r"""
---
module: block_volume
short_description: Create a Scaleway block storage volume and attach it
version_added: "0.1.0"
description:
  - Creates an empty block storage volume when no volume in the project and
    zone has the given name, and attaches it to an instance.
  - Never deletes, detaches or resizes a volume. It fails when several volumes
    have the name, when the size differs, or when another resource uses the
    volume.
  - Succeeds only once the attachment is complete. A run that finds an
    unfinished attachment waits for it. A failed volume or attachment is an
    error, in check mode too.
  - Does not guard against concurrent runs. Two runs that both find no volume
    can each create one, after which the module refuses the ambiguous name.
  - Supports check mode.
options:
  api_token:
    description:
      - The secret key of a Scaleway API key. Read from E(SCW_SECRET_KEY) when
        not given.
    type: str
    required: true
  api_url:
    description:
      - The API's base URL.
    type: str
    default: https://api.scaleway.com
  zone:
    description:
      - The zone that holds the volume and the instance, such as V(fr-par-1).
    type: str
    required: true
  project_id:
    description:
      - The project that owns the volume.
    type: str
    required: true
  name:
    description:
      - The volume's name, matched exactly.
    type: str
    required: true
  size_gb:
    description:
      - The volume's size in units of 10^9 bytes.
    type: int
    required: true
  server_id:
    description:
      - The instance to attach the volume to.
    type: str
    required: true
  perf_iops:
    description:
      - The performance class of a new volume. An existing volume keeps its
        own.
    type: int
    choices: [5000, 15000]
    default: 5000
  tags:
    description:
      - Tags of a new volume. An existing volume keeps its own.
    type: list
    elements: str
    default: []
  validate_certs:
    description:
      - Whether to verify the API's certificate.
    type: bool
    default: true
  wait_timeout:
    description:
      - The longest wait, in seconds, for each of creation and attachment.
    type: int
    default: 120
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Provide the data volume
  df12.scaleway.block_volume:
    api_token: "{{ scaleway_token }}"
    zone: fr-par-1
    project_id: "{{ scaleway_project }}"
    name: example-data
    size_gb: 10
    server_id: "{{ instance.msg.id }}"
  delegate_to: localhost
  register: data_volume
"""

RETURN = r"""
volume:
  description:
    - The volume's last known state. Empty in check mode when the volume does
      not exist yet.
  returned: success
  type: dict
  contains:
    id:
      description: The volume's identifier.
      type: str
    name:
      description: The volume's name.
      type: str
    size_gb:
      description: The volume's size in units of 10^9 bytes.
      type: float
    status:
      description: The volume's status, such as V(in_use).
      type: str
    owners:
      description: The identifiers of the resources that use the volume.
      type: list
      elements: str
device:
  description:
    - The volume's stable device path on the instance. Empty in check mode when
      the volume does not exist yet.
  returned: success
  type: str
  sample: /dev/disk/by-id/scsi-0SCW_sbs_volume-6f3a2f3e-0f0b-4c39-8d5f-0d4b7d1f2a55
"""

REQUEST_TIMEOUT = 30
HTTP_ERROR = 400


def _connect(module: AnsibleModule) -> Send:
    """Bind the module's address and key to a request function.

    Returns
    -------
    Send
        Sends authenticated requests.
    """
    headers = {
        "X-Auth-Token": module.params["api_token"],
        "Content-Type": "application/json",
    }

    def send(method: str, path: str, body: Json | None = None) -> Json:
        """Send one request and decode its answer.

        Returns
        -------
        dict[str, Any]
            The decoded answer.

        Raises
        ------
        BlockStorageError
            If the API refuses the request, cannot be reached, or does not
            answer in JSON.
        """
        response, info = fetch_url(
            module,
            module.params["api_url"].rstrip("/") + path,
            data=None if body is None else json.dumps(body),
            headers=headers,
            method=method,
            timeout=REQUEST_TIMEOUT,
        )
        if not 0 < info["status"] < HTTP_ERROR:
            detail = info.get("body") or info["msg"]
            msg = f"{method} {path} failed with status {info['status']}: {detail}"
            raise block_storage.BlockStorageError(msg)
        try:
            return json.loads(response.read() or "{}")
        except ValueError as error:
            msg = f"{method} {path} was not answered in JSON: {error}"
            raise block_storage.BlockStorageError(msg) from error

    return send


def _request(params: dict[str, typ.Any]) -> block_storage.VolumeRequest:
    """Read the wanted volume from the module's parameters.

    Returns
    -------
    VolumeRequest
        The volume and its instance.
    """
    return block_storage.VolumeRequest(
        name=params["name"],
        size_gb=params["size_gb"],
        perf_iops=params["perf_iops"],
        tags=tuple(params["tags"]),
        server_id=params["server_id"],
    )


def _describe(volume: block_storage.Volume | None) -> dict[str, object]:
    """Build the module's return values for a volume.

    Returns
    -------
    dict[str, object]
        The ``volume`` and ``device`` values, empty without a volume.
    """
    if volume is None:
        return {"volume": {}, "device": ""}
    described = {
        "id": volume.identifier,
        "name": volume.name,
        "size_gb": volume.size_gb,
        "status": volume.status,
        "owners": sorted(volume.owners),
    }
    return {"volume": described, "device": device_path(volume)}


def main() -> None:
    """Run the module."""
    spec: dict[str, dict[str, typ.Any]] = {
        "api_token": {
            "type": "str",
            "required": True,
            "no_log": True,
            "fallback": (env_fallback, ["SCW_SECRET_KEY"]),
        },
        "api_url": {"type": "str", "default": "https://api.scaleway.com"},
        "zone": {"type": "str", "required": True},
        "project_id": {"type": "str", "required": True},
        "name": {"type": "str", "required": True},
        "size_gb": {"type": "int", "required": True},
        "server_id": {"type": "str", "required": True},
        "perf_iops": {"type": "int", "choices": [5000, 15000], "default": 5000},
        "tags": {"type": "list", "elements": "str", "default": []},
        "validate_certs": {"type": "bool", "default": True},
        "wait_timeout": {"type": "int", "default": 120},
    }
    module = AnsibleModule(argument_spec=spec, supports_check_mode=True)
    store = ScalewayVolumes(
        _connect(module), module.params["zone"], module.params["project_id"]
    )
    try:
        outcome = block_storage.provide_volume(
            store,
            _request(module.params),
            block_storage.WaitPolicy(module.params["wait_timeout"]),
            check_mode=module.check_mode,
        )
    except block_storage.BlockStorageError as error:
        module.fail_json(msg=str(error))
        return
    module.exit_json(changed=outcome.changed, **_describe(outcome.volume))


if __name__ == "__main__":
    main()
