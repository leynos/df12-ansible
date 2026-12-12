# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Share the repository-pack contract across native agent documentation."""


class ModuleDocFragment:
    """Provide common repository-pack metadata to Ansible's fragment loader.

    Attributes
    ----------
    DOCUMENTATION : str
        Shared source, publication, ownership, and check-mode documentation.

    Notes
    -----
    Native destinations and owner defaults remain in each agent adapter.
    Ansible merges this fragment when expanding module documentation.
    """

    DOCUMENTATION = r"""
description:
  - Cache repository objects once and publish complete packs, including supporting
    files.
  - Require exactly one root-level C(skills/) or C(skill/) directory containing packs
    with C(SKILL.md).
  - Reject duplicate selected names, escaping symlinks, gitlinks, and conflicting
    co-owner content.
  - The next repository convergence restores packs changed by individual skill
    writes.
  - Individual absent operations are followed by reinstallation; choose distinct names
    when combining APIs.
options:
  repositories:
    description:
      - Repository URL strings or mappings with C(url), C(version), C(include), and
        C(refresh).
      - Version defaults to C(HEAD). Include selects pack names; omitted include selects
        all packs.
      - Refresh is C(always) by default or C(missing) to fetch only absent refs.
      - Credentials are excluded from returned repository identities and errors.
    type: list
    elements: raw
    required: true
  state:
    description:
      - Present converges this owner's packs; absent releases ownership and prunes only
        final-owner packs.
    type: str
    choices: [present, absent]
    default: present
  scope:
    description:
      - Select the native user or project destination unless path is supplied.
    type: str
    choices: [user, project]
    default: user
  project_dir:
    description:
      - Project directory required for project scope without an explicit path.
    type: path
  path:
    description:
      - Explicit skills directory, taking precedence over scope-derived paths.
    type: path
  cache_dir:
    description:
      - Shared managed-user cache directory; defaults to C(~/.cache/agent-skills-git).
      - Existing cache and lock directories must be owned by the managed user with
        mode C(0700). Their permissions are validated rather than changed.
      - Bare repositories use a sanitized basename plus twelve hexadecimal URL hash
        characters.
    type: path
  cache_max_age:
    description:
      - Successful-fetch reuse window in seconds for always-refresh sources; zero checks
        every run.
    type: int
    default: 0
  coordinated_owners:
    description:
      - Owner identifiers explicitly declared to want the same repository list.
      - Use only after verifying matching selections for every listed owner.
      - Their shared pack provenance can advance together to a new release ref.
      - Omitted owners retain independent conflicting-pin protection.
    type: list
    elements: str
    default: []
  conflict:
    description:
      - Fail preserves unmanaged packs; adopt replaces and records them as managed
        packs.
      - Unrelated operator-owned skills are preserved under both policies.
    type: str
    choices: [fail, adopt]
    default: fail
notes:
  - The Git binary is required on the managed host.
  - Ownership is recorded in C(.agent-skills-git.json) inside the destination.
  - Replacement removes stale files in managed packs and restores Git regular-file
    permissions to C(0644) or C(0755). Local changes to managed-file permissions are
    treated as drift.
  - Existing skills-root directory permissions are preserved.
  - Check mode writes neither cache nor destination. Uncached remote trees have deferred
    discovery.
"""
