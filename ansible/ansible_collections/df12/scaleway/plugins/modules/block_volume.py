#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Provide a Scaleway block storage volume attached to an instance."""

from __future__ import annotations

import json
import typing as typ

from ansible.module_utils.basic import AnsibleModule, env_fallback
from ansible.module_utils.urls import fetch_url
from ansible_collections.df12.scaleway.plugins.module_utils import block_storage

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
    - The volume as the API describes it. Empty in check mode when the volume
      does not exist yet.
  returned: success
  type: dict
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


def _connect(module: AnsibleModule) -> block_storage.Api:
    """Bind the module's address and key to a request function.

    Returns
    -------
    Api
        Sends authenticated requests.
    """
    headers = {
        "X-Auth-Token": module.params["api_token"],
        "Content-Type": "application/json",
    }

    def send(
        method: str, path: str, body: block_storage.Json | None = None
    ) -> block_storage.Json:
        """Send one request and decode its answer.

        Returns
        -------
        dict[str, Any]
            The decoded answer.

        Raises
        ------
        BlockStorageError
            If the API refuses the request or cannot be reached.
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
        return json.loads(response.read() or "{}")

    return send


def _provide(module: AnsibleModule) -> tuple[bool, block_storage.Json]:
    """Bring the volume to the requested state, unless in check mode.

    Returns
    -------
    tuple[bool, dict[str, Any]]
        Whether anything changed, and the volume.
    """
    params = module.params
    request = block_storage.VolumeRequest(
        zone=params["zone"],
        project_id=params["project_id"],
        name=params["name"],
        size_gb=params["size_gb"],
        perf_iops=params["perf_iops"],
        tags=tuple(params["tags"]),
        wait_timeout=params["wait_timeout"],
    )
    api = _connect(module)
    server_id = params["server_id"]
    volume = block_storage.find_volume(api, request)
    if volume is not None and block_storage.is_attached(volume, server_id):
        return False, volume
    if module.check_mode:
        return True, volume or {}
    if volume is None:
        volume = block_storage.create_volume(api, request)
    volume_id = volume["id"]
    block_storage.wait_for_status(api, request, volume_id, "available")
    block_storage.attach_volume(api, request.zone, server_id, volume_id)
    return True, block_storage.wait_for_status(api, request, volume_id, "in_use")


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
    try:
        changed, volume = _provide(module)
    except block_storage.BlockStorageError as error:
        module.fail_json(msg=str(error))
        return
    device = f"/dev/disk/by-id/scsi-0SCW_sbs_volume-{volume['id']}" if volume else ""
    module.exit_json(changed=changed, volume=volume, device=device)


if __name__ == "__main__":
    main()
