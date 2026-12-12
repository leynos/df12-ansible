#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Remove obsolete global Weave activation lines in one pass.

The Weave role used to invoke ``ansible.builtin.lineinfile`` once for every
historical file extension, which cost one remote module invocation per
extension on every converge. This module reads the global Git attributes file
once, removes every exact ``*.<extension> merge=weave`` line whose extension
is no longer enrolled (or is refused), preserves every other byte, and reports
the outcome. It performs no policy decisions of its own: the historical,
enrolled and refused vectors are inputs supplied by the role.
"""

from __future__ import annotations

import os
import tempfile
import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    weave_attributes,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.config_io import (
    log_operation,
)

DOCUMENTATION = r"""
---
module: weave_attributes_cleanup
short_description: Remove obsolete global Weave activation lines
version_added: "1.0.0"
description:
  - Remove every historical C(*.<extension> merge=weave) line that is no
    longer enrolled, or that belongs to the refused set, from the global Git
    attributes file.
  - The module reads the file once and rewrites it at most once. It removes
    every matching duplicate and preserves every other byte, including
    comments, other merge drivers, near matches, the file's newline style
    and a missing final newline.
  - A missing file is a no-op. An empty removable set is a no-op that does
    not read the file.
  - A symbolic link is resolved once for the read and the replacement, and the
    resolution is checked again after it. A link retargeted before or during
    the replacement fails the module rather than writing the wrong file or
    reporting a success that leaves the named file uncleaned.
  - The path is resolved with filesystem-aware symbolic-link resolution, never
    lexically, so a C(..) after a link component addresses the link target's
    parent instead of the link's own parent.
  - Cleanup deliberately runs before extension validation, so a refused
    extension that an operator requests is still removed. This module does
    not validate the enrolled or refused vectors.
options:
  path:
    description:
      - Global Git attributes file to clean.
    type: path
    required: true
  historical_extensions:
    description:
      - Every extension a historical role version enrolled globally.
      - Entries are matched literally and must be bare file extensions.
    type: list
    elements: str
    required: true
  enrolled_extensions:
    description:
      - Extensions the current configuration requests.
      - A historical extension in this vector is kept unless it is also
        refused.
    type: list
    elements: str
    required: true
  refused_extensions:
    description:
      - Extensions that must never stay enrolled user-wide.
      - A historical extension in this vector is removed even when the
        requested enrolment names it.
    type: list
    elements: str
    required: true
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Remove legacy global Weave activation
  df12.agent_configs.weave_attributes_cleanup:
    path: "{{ weave_global_attributes_path }}"
    historical_extensions: "{{ weave_legacy_merge_extensions }}"
    enrolled_extensions: "{{ weave_global_merge_extensions }}"
    refused_extensions: "{{ weave_global_merge_refused_extensions }}"
  register: weave_legacy_cleanup
"""

RETURN = r"""
path:
  description: Attributes file the module addressed.
  returned: always
  type: str
  sample: /home/operator/.config/git/attributes
changed:
  description: Whether any obsolete activation line was removed.
  returned: always
  type: bool
  sample: true
file_existed:
  description: Whether the addressed file existed.
  returned: always
  type: bool
  sample: true
removed_count:
  description: Number of obsolete activation lines removed.
  returned: always
  type: int
  sample: 2
removed_extensions:
  description:
    - Extensions whose activation line was removed, in historical order and
      without duplicates.
  returned: always
  type: list
  elements: str
  sample: ["js", "md"]
removable_extensions:
  description:
    - The complete removable set the module computed, in historical order
      and without duplicates. Reported even when the file holds none of its
      lines.
  returned: always
  type: list
  elements: str
  sample: ["js", "go", "md"]
removed_lines:
  description:
    - The exact removed lines, decoded with ``backslashreplace`` so a line
      that is not valid UTF-8 remains visible.
  returned: always
  type: list
  elements: str
  sample: ["*.js merge=weave"]
diff:
  description:
    - Content diff, present only when ``--diff`` was requested.
    - Absent when the module did not read the file, such as a missing file or
      an empty removable set, so an unread file is never described as empty.
  returned: when diff mode is enabled and the file was read
  type: dict
"""

_CLEANUP_LOG = "weave_attributes_cleanup"
_MISSING = "file not present"


class _FileState(typ.NamedTuple):
    """What the run observed about the attributes file before reporting.

    ``content_read`` is separate from ``existed``: an empty removable set and
    a missing file both skip the read, so neither may describe the file's
    content in a diff.
    """

    existed: bool
    content_read: bool


def _fail_io(
    module: AnsibleModule, action: str, path: str, exc: OSError | RuntimeError
) -> None:
    """Fail with an action-specific I/O message and log the failure."""
    log_operation(
        module,
        f"{_CLEANUP_LOG}_failed",
        action=action,
        path=path,
        error=str(exc),
    )
    module.fail_json(
        msg=f"Failed to {action} the global Git attributes file {path}: {exc}"
    )


def _validate(module: AnsibleModule, historical: list[str]) -> None:
    """Fail the module when a historical entry cannot form an exact line."""
    try:
        weave_attributes.validate_historical_extensions(historical)
    except ValueError as exc:
        module.fail_json(msg=f"Invalid Weave legacy extension vector: {exc}")


def _resolve_target(module: AnsibleModule, path: str) -> Path:
    """Resolve *path* once so the read and the rewrite share one target.

    Returns
    -------
    Path
        The resolved target. A missing final component is returned as a path
        rather than raising, which keeps a missing file a no-op.
    """
    try:
        return Path(path).resolve()
    except (OSError, RuntimeError) as exc:
        _fail_io(module, "resolve", path, exc)
        return Path(path)


def _read_existing(module: AnsibleModule, path: str, target: Path) -> bytes | None:
    """Read *target*, returning ``None`` when it is missing.

    Returns
    -------
    bytes | None
        The file content, or ``None`` when the target is absent or was a
        broken symbolic link.
    """
    try:
        return target.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        _fail_io(module, "read", path, exc)
        return None


def _require_target(module: AnsibleModule, path: str, target: Path) -> None:
    """Fail unless *path* still resolves to *target*.

    A symbolic link can be retargeted at any moment, so a check narrows the
    window rather than closing it. The one after the replacement cannot undo a
    retarget, but it stops the module reporting success when ``path`` no longer
    names the file it cleaned.
    """
    current = _resolve_target(module, path)
    if current != target:
        module.fail_json(
            msg=(
                f"The global Git attributes file {path} was retargeted: "
                f"it now resolves to {current} instead of {target}"
            )
        )


def _rewrite(module: AnsibleModule, path: str, target: Path, content: bytes) -> None:
    """Replace *target* with *content*, preserving metadata.

    The target comes from the read, so a symlink retargeted in between is
    refused rather than written: the cleaned bytes must land on the file they
    were computed from. The staging file lives beside the target so the final
    rename is atomic, and ``atomic_move`` copies the target's ownership and
    mode onto it. Replacing the resolved target keeps the link itself.
    """
    _require_target(module, path, target)
    staged: Path | None = None
    try:
        descriptor, name = tempfile.mkstemp(
            prefix=".weave-attributes-", dir=str(target.parent)
        )
        staged = Path(name)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
        module.atomic_move(str(staged), str(target))
        staged = None
    except OSError as exc:
        _fail_io(module, "rewrite", path, exc)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
    _require_target(module, path, target)


def _result(
    path: str,
    plan: weave_attributes.CleanupPlan,
    state: _FileState,
    *,
    diff_mode: bool,
) -> weave_attributes.CleanupResult:
    """Build the structured module result for *plan*.

    Returns
    -------
    CleanupResult
        The result fields, including an Ansible content diff when requested
        and the file was read.
    """
    result = weave_attributes.CleanupResult(
        path=path,
        changed=plan.changed,
        file_existed=state.existed,
        removed_count=len(plan.removed_lines),
        removed_extensions=list(plan.removed_extensions),
        removable_extensions=list(plan.removable_extensions),
        removed_lines=[
            line.decode("utf-8", "backslashreplace") for line in plan.removed_lines
        ],
    )
    if diff_mode and state.content_read:
        result["diff"] = {
            "before": plan.before.decode("utf-8", "backslashreplace"),
            "after": plan.after.decode("utf-8", "backslashreplace"),
            "before_header": f"{path} (content)",
            "after_header": f"{path} (content)",
        }
    return result


def _argument_spec() -> dict[str, dict[str, object]]:
    """Return the module's argument specification.

    Returns
    -------
    dict[str, dict[str, object]]
        Options for ``AnsibleModule``. Each option gets its own dictionary, so
        no two options ever share one specification.
    """
    extensions = ("historical_extensions", "enrolled_extensions", "refused_extensions")
    spec: dict[str, dict[str, object]] = {"path": {"type": "path", "required": True}}
    spec.update(
        (name, {"type": "list", "elements": "str", "required": True})
        for name in extensions
    )
    return spec


def _finish(
    module: AnsibleModule,
    path: str,
    plan: weave_attributes.CleanupPlan,
    state: _FileState,
) -> None:
    """Report *plan*, log the outcome and exit the module.

    ``exit_json`` raises, so callers return immediately after this call. A
    missing file is logged as the reason nothing ran.
    """
    result = _result(path, plan, state, diff_mode=module._diff)
    fields: dict[str, object] = {
        "path": path,
        "changed": plan.changed,
        "removed_count": len(plan.removed_lines),
        "check_mode": module.check_mode,
    }
    if not state.existed:
        fields["msg"] = _MISSING
    log_operation(module, _CLEANUP_LOG, **fields)
    module.exit_json(**result)


def main() -> None:
    """Run the Ansible module entrypoint."""
    module = AnsibleModule(argument_spec=_argument_spec(), supports_check_mode=True)

    # ``path`` is kept exactly as Ansible expanded it (``~`` and variables),
    # because ``expand_path`` also collapses ``..`` lexically. A ``..`` after a
    # symbolic link must be resolved against the link target, so the filesystem
    # alone may decide which file is addressed.
    path = typ.cast("str", module.params["path"])
    historical = typ.cast("list[str]", module.params["historical_extensions"])
    _validate(module, historical)
    removable = weave_attributes.removable_extensions(
        historical,
        typ.cast("list[str]", module.params["enrolled_extensions"]),
        typ.cast("list[str]", module.params["refused_extensions"]),
    )

    if not removable:
        # Nothing can match, so do not read or rewrite the file at all.
        _finish(
            module,
            path,
            weave_attributes.no_change_plan(removable),
            _FileState(existed=Path(path).exists(), content_read=False),
        )
        return

    target = _resolve_target(module, path)
    content = _read_existing(module, path, target)
    if content is None:
        _finish(
            module,
            path,
            weave_attributes.no_change_plan(removable),
            _FileState(existed=False, content_read=False),
        )
        return

    plan = weave_attributes.plan_cleanup(content, removable)
    if plan.changed and not module.check_mode:
        _rewrite(module, path, target, plan.after)
    _finish(module, path, plan, _FileState(existed=True, content_read=True))


if __name__ == "__main__":
    main()
