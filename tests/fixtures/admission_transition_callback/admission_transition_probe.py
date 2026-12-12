"""Record restart-marker presence at the configuration-write task boundary.

Ansible Runner delivers task events asynchronously, so reading the marker from
an event callback can observe a later clear. This notification callback runs in
the playbook process when the configuration task reports a change, and appends
the marker state to the file named by ``ADMISSION_TRANSITION_PROBE``. The
transition harness enables it only for its disposable role.
"""

from __future__ import annotations

import json
import os
import pathlib
import typing as typ

from ansible.plugins.callback import CallbackBase

TASK_CONFIG_WRITE = "Write the supervisor configuration"


class CallbackModule(CallbackBase):
    """Append the marker state when the configuration is replaced."""

    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "notification"
    CALLBACK_NAME = "admission_transition_probe"
    CALLBACK_NEEDS_ENABLED = True

    @typ.override
    def v2_runner_on_ok(self, result: _TaskResult) -> None:
        """Record marker presence for a changed configuration write.

        Parameters
        ----------
        result
            Ansible task result for the completed task.
        """
        task = result._task.get_name().rsplit(" : ", 1)[-1]
        if task != TASK_CONFIG_WRITE or result._result.get("changed") is not True:
            return
        probe = os.environ.get("ADMISSION_TRANSITION_PROBE")
        marker = os.environ.get("ADMISSION_TRANSITION_MARKER")
        if not probe or not marker:
            return
        with pathlib.Path(probe).open("a", encoding="utf-8") as stream:
            stream.write(
                json.dumps({
                    "config_write": True,
                    "marker": pathlib.Path(marker).exists(),
                })
                + "\n"
            )


class _Task(typ.Protocol):
    """Subset of an Ansible task used by the probe."""

    def get_name(self) -> str:
        """Return the task name."""


class _TaskResult(typ.Protocol):
    """Subset of an Ansible task result used by the probe."""

    _task: _Task
    _result: dict[str, object]
