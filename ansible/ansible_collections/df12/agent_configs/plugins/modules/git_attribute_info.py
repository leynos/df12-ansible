#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Report Git attribute values for many paths and repositories in one call.

This Ansible module accepts structured query groups, each naming an absolute
repository, relative paths and Git attribute names. It validates the request
with ``git_attributes``, coalesces compatible groups, runs one ``git check-attr
-z`` process per group with ``git_attribute_protocol``, and returns one
observation per requested path and attribute. Git alone resolves attribute
precedence, so the module never parses ``.gitattributes`` or builds a shell
string. It is read-only in normal and check mode, reports ``changed: false``,
and fails the task on malformed output, an unreadable work tree or a missing
Git executable rather than reporting those as ``unspecified``.
"""

from __future__ import annotations

import os
import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    git_attribute_process as process,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    git_attribute_protocol as protocol,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    git_attributes,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

DOCUMENTATION = r"""
---
module: git_attribute_info
short_description: Report Git attribute values for many paths in one call
version_added: "1.1.0"
description:
  - Resolve Git attributes for one or more repositories in a single module
    invocation.
  - Each query names a repository, one or more paths relative to that
    repository and one or more Git attribute names. Git decides the effective
    value from its system, global, per-directory, per-repository and
    C(.git/info/attributes) files, so the module never parses C(.gitattributes)
    itself.
  - The module is read-only, reports C(changed=false) in normal and check mode,
    and never writes an attributes file.
  - Every requested path and attribute pair is returned exactly once and is
    correlated with the C(id) of the query that requested it. Malformed or
    truncated Git output, an unreadable work tree and a missing C(git)
    executable fail the task instead of being reported as C(unspecified).
  - Compatible queries share one C(git check-attr -z) process, so a caller can
    batch many paths and repositories without one process per path.
options:
  queries:
    description:
      - One or more structured query groups.
      - A query identity must be unique across the request. A path or attribute
        must not repeat within one query, and two queries that share a
        repository and attribute vector must not request the same path.
    type: list
    elements: dict
    required: true
    options:
      id:
        description:
          - Stable caller identity echoed on every observation from this query.
        type: str
        required: true
      repository:
        description:
          - Absolute path to the root of the repository work tree.
          - The value is passed to C(git -C) unchanged; C(~) and environment
            variables are not expanded.
          - The path must be the root of a work tree, so a linked worktree
            whose C(.git) is a file is accepted. A subdirectory, a bare
            repository, or one that Git resolves elsewhere (for example
            through C(core.worktree)) is rejected.
        type: str
        required: true
      paths:
        description:
          - Paths relative to I(repository) whose attributes are resolved.
        type: list
        elements: str
        required: true
      attributes:
        description:
          - Git attribute names to resolve for each path.
        type: list
        elements: str
        required: true
requirements:
  - git >= 1.8.5
notes:
  - Check mode is supported and behaves identically to normal mode.
  - Git 1.8.5 is the first release that honours C(-z) on C(check-attr) input
    as well as output and provides C(git -C), so both interfaces the module
    relies on exist from that version.
  - The module runs one C(git check-attr --stdin -z) process per repository
    and attribute vector, plus one C(git rev-parse --show-toplevel) root
    check per repository, and never invokes a shell. Paths reach Git on
    standard input as a NUL-delimited list, beyond any argument limit.
  - C(git check-attr) prints the same field for a negated attribute and for an
    attribute assigned the literal string C(set), C(unset) or C(unspecified),
    so a returned named state cannot prove which of the two applied.
  - Observations follow the order of the submitted queries. Queries that share
    a repository and attribute vector share a Git process but not a position in
    the result.
  - C(GIT_DIR), C(GIT_WORK_TREE) and C(GIT_COMMON_DIR) are removed from the
    query process environment so an inherited value cannot redirect C(git -C)
    to a different repository. Every other Git setting is preserved, including
    C(GIT_INDEX_FILE), C(GIT_ATTR_SOURCE) and the effective user's
    configuration, so an inherited index, attribute source or attributes file
    is honoured exactly as C(git check-attr) honours it.
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Resolve the merge driver for each managed repository
  df12.agent_configs.git_attribute_info:
    queries:
      - id: ordinary
        repository: /srv/repos/ordinary
        paths: [src/main.rs]
        attributes: [merge]
      - id: bypassed
        repository: /srv/repos/bypassed
        paths: [src/main.rs]
        attributes: [merge]
  register: weave_attributes
  changed_when: false

- name: Fail unless every observation assigns the Weave driver
  ansible.builtin.assert:
    that:
      - item.state in ['set', 'value']
      - item.value == 'weave'
    fail_msg: "{{ item.query }}: {{ item.path }} -> {{ item.state }} {{ item.value }}"
  loop: "{{ weave_attributes.observations }}"
"""

RETURN = r"""
changed:
  description: Always C(false); the module never modifies the managed host.
  returned: always
  type: bool
observations:
  description:
    - One entry per requested query, path and attribute in caller order.
  returned: success
  type: list
  elements: dict
  contains:
    query:
      description: The C(id) of the query that requested this observation.
      returned: always
      type: str
    repository:
      description: Repository work tree passed to C(git -C).
      returned: always
      type: str
    path:
      description: Requested path relative to the repository work tree.
      returned: always
      type: str
    attribute:
      description: Requested Git attribute name.
      returned: always
      type: str
    state:
      description:
        - C(set) for a truthy attribute, C(unset) for a negated attribute,
          C(unspecified) when no attributes file mentions it, or C(value) when
          Git returns a string value.
        - Git prints the same field for a named state and for an attribute
          assigned that literal string, so C(unset) covers both C(-merge) and
          C(merge=unset) and cannot tell them apart.
      returned: always
      type: str
      choices: [set, unset, unspecified, value]
    value:
      description:
        - Git's raw protocol value. It equals the state for the three named
          states and carries the assigned string otherwise.
      returned: always
      type: str
"""


def _resolve_git(module: AnsibleModule) -> str:
    """Return the Git executable or raise with an actionable message.

    Returns
    -------
    str
        Absolute path to the managed host's Git executable.

    Raises
    ------
    GitProcessError
        If Git is not installed or not on the effective user's ``PATH``.
    """
    git = module.get_bin_path("git", required=False)
    if git is None:
        msg = (
            f"{git_attributes.ERROR_PREFIX} git-unavailable: Git is not "
            "installed or not on PATH for the effective user, so "
            "attributes cannot be resolved"
        )
        raise process.GitProcessError(msg)
    return git


def _require_work_tree(
    runner: process.GitRunner, git_executable: str, repository: str
) -> None:
    """Fail unless Git resolves *repository* to itself as its work-tree root.

    A ``.git`` entry inside the path is not evidence enough: a repository whose
    ``core.worktree`` names another directory would make ``git -C repository
    check-attr`` read that directory's attributes while every observation still
    named *repository*. Git's own ``rev-parse --show-toplevel`` is
    authoritative, and it also rejects a subdirectory, a bare repository and a
    path that does not exist yet.

    Raises
    ------
    GitProcessError
        If Git resolves the path somewhere other than *repository*.
    """
    path = Path(repository)
    if not path.exists():
        # Git owns the diagnostic for a path it cannot read at all.
        return
    argv = [git_executable, "-C", repository, "rev-parse", "--show-toplevel"]
    returncode, stdout, _stderr = runner(argv, repository=repository)
    if returncode == 0 and isinstance(stdout, bytes):
        # Git terminates its output with exactly one newline, and a work-tree
        # root may itself end in newlines, so only that terminator is removed.
        effective = Path(os.fsdecode(stdout.removesuffix(b"\n"))).resolve()
        if effective == path.resolve():
            return
    msg = (
        f"{git_attributes.ERROR_PREFIX} invalid-repository: "
        f"{repository!r} is not the root of a Git work tree"
    )
    raise process.GitProcessError(msg)


def _observe_group(
    runner: process.GitRunner,
    git_executable: str,
    group: git_attributes.AttributeGroup,
) -> tuple[protocol.AttributeObservation, ...]:
    """Run one group's Git query and return its correlated observations.

    Parameters
    ----------
    runner : process.GitRunner
        Narrow process boundary for this invocation.
    git_executable : str
        Resolved Git executable.
    group : git_attributes.AttributeGroup
        Group of compatible queries to answer in one process.

    Returns
    -------
    tuple[protocol.AttributeObservation, ...]
        One observation per requested path and attribute.

    Raises
    ------
    GitProcessError
        If the query process exits non-zero. A malformed or truncated answer
        raises from the parser with the same base class.
    """
    argv = list(protocol.build_argv(git_executable, group))
    returncode, stdout, stderr = runner(
        argv, repository=group.repository, data=protocol.stdin_payload(group)
    )
    if returncode != 0:
        raise process.GitProcessError(
            process.describe_failure(group, returncode, stderr)
        )
    resolved = protocol.parse_check_attr(stdout, group=group)
    return protocol.group_observations(group, resolved)


def _results_in_caller_order(
    queries: cabc.Sequence[git_attributes.AttributeQuery],
    resolved: cabc.Mapping[
        str, cabc.Mapping[tuple[str, str], protocol.AttributeObservation]
    ],
) -> list[dict[str, str]]:
    """Rebuild the caller's order from resolved observations.

    Returns
    -------
    list[dict[str, str]]
        Serialized observations in caller order, one per requested pair.
    """
    rows: list[dict[str, str]] = []
    for query in queries:
        by_key = resolved[query.query_id]
        for path in query.paths:
            for attribute in query.attributes:
                observation = by_key[path, attribute]
                rows.append(observation.as_result())
    return rows


def _observations(
    module: AnsibleModule, queries: object, runner: process.GitRunner
) -> list[dict[str, str]]:
    """Validate, coalesce and resolve every requested attribute.

    Parameters
    ----------
    module : AnsibleModule
        Module supplying the managed-host executable lookup.
    queries : object
        Raw ``queries`` argument from the playbook.
    runner : process.GitRunner
        Narrow process boundary for this invocation.

    Returns
    -------
    list[dict[str, str]]
        Serialized observations in caller order.

    Raises
    ------
    GitAttributeError
        After reporting it through ``module.fail_json``, so a caller that
        replaces that method still cannot continue with a partial result.
    """
    try:
        validated = git_attributes.validate_queries(queries)
        groups = git_attributes.coalesce_queries(validated)
        git_executable = _resolve_git(module)
        # One validation query per repository, not per query: several queries
        # commonly share a repository, and dict.fromkeys keeps first-seen order.
        for repository in dict.fromkeys(query.repository for query in validated):
            _require_work_tree(runner, git_executable, repository)
        # Coalescing moves compatible queries together, so a caller that
        # interleaves repositories would otherwise receive its results grouped
        # rather than in the documented order. Collect every observation first,
        # then rebuild the caller's order from the validated queries.
        resolved: dict[str, dict[tuple[str, str], protocol.AttributeObservation]] = {}
        for group in groups:
            for observation in _observe_group(runner, git_executable, group):
                resolved.setdefault(observation.query_id, {})[
                    observation.path, observation.attribute
                ] = observation
        return _results_in_caller_order(validated, resolved)
    except git_attributes.GitAttributeError as exc:
        module.fail_json(msg=str(exc))
        raise


# The narrow process seam: tests replace this factory with a runner built on a
# fake executor instead of patching the shared ``subprocess`` module.
_default_runner: cabc.Callable[[], process.GitRunner] = process.GitRunner


def main() -> None:
    """Run the Ansible module entrypoint."""
    module = AnsibleModule(
        argument_spec={"queries": git_attributes.QUERIES_SPEC},
        supports_check_mode=True,
    )
    observations = _observations(module, module.params["queries"], _default_runner())
    module.exit_json(changed=False, observations=observations)


if __name__ == "__main__":
    main()
