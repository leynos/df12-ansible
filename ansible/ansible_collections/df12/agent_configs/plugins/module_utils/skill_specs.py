"""Declare one slug-addressed skill module's facts and build its schema.

Six of the skill CLIs this collection installs are one module with different
constants: the base directories their skills live under, the front-matter keys
they manage, and the argument-spec entries they add. Those constants, the
nine-entry schema they are assembled into, and the two builders that read them
are therefore data rather than per-module code. Written out per module, the
same dictionary appeared seven times and the same front-matter call six, so a
new parameter had to be added in two places and the two could disagree.

Such declarations live here rather than beside the run engine in
:mod:`skill_resources` because Ansible needs the full schema before the module
instance exists: the argument specification cannot be read off a module, so it
is assembled from the declaration first. A CLI therefore declares its facts
once, and both its schema and its front matter follow from that declaration.

The names below are re-exported from :mod:`skill_resources`, so a skill module
still takes everything skill-related from the one facade it already imports.
"""

from __future__ import annotations

import dataclasses
import typing as typ

from .frontmatter_common import FrontmatterDefinition, build_declared_frontmatter

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .config_paths import SlugScopedLocations


@dataclasses.dataclass(frozen=True, slots=True)
class SkillModuleSpec:
    """Everything one skill CLI declares about itself.

    The six slug-addressed skill CLIs are one module with different constants,
    and these are the constants. Grouping them means a CLI states its own facts
    once and the shared run reads them from one place, so the call site cannot
    transpose the ordered ``managed_fields`` mapping and the ``protected_keys``
    set, which are both sequences of key names.

    Attributes
    ----------
    locations : SlugScopedLocations
        The base directories this CLI's skills live under.
    managed_fields : Mapping[str, str]
        Front-matter key to module parameter name, in render order.
    protected_keys : Sequence[str]
        Managed keys the operator's ``metadata`` must not replace.
    optional_arguments : Mapping[str, Any]
        Argument-spec entries this CLI adds to the standard skill schema.
    required_if : Sequence[Sequence[str | Sequence[str]]]
        Ansible ``required_if`` clauses; Goose and DeepSeek-TUI require a
        description while the skill exists.
    resolution_label : str
        CLI label used in path-resolution failures. Goose and DeepSeek-TUI
        retain their established branded error wording; other skills use
        ``skill``.
    operation : str or None
        Log operation name. When omitted the CLI emits no structured log,
        which is what three of the six do; when set, every run logs under
        this identifier, whether or not ``report_state_transition`` is set.
    report_state_transition : bool
        Whether the result carries ``state_transition``. Only Goose and
        DeepSeek-TUI publish that key. It is declared separately from
        ``operation`` because Cursor CLI logs without publishing the key, so
        neither flag can be derived from the other. The ``isdir`` probe is
        driven by the transition label being read at all, which is either flag,
        so Cursor CLI pays for the probe because its log consumes the label.
    """

    locations: SlugScopedLocations
    managed_fields: cabc.Mapping[str, str]
    protected_keys: cabc.Sequence[str] = ()
    optional_arguments: cabc.Mapping[str, typ.Any] = dataclasses.field(
        default_factory=dict
    )
    required_if: cabc.Sequence[cabc.Sequence[str | cabc.Sequence[str]]] = ()
    resolution_label: str = "skill"
    operation: str | None = None
    report_state_transition: bool = False


# The schema every slug-addressed skill module declares. It is one value
# rather than a per-module literal because Ansible fixes the parameter names
# and the unit suite pins the rendered spec, so the order is part of the
# contract and a module that restated it could drift from its peers.
_STANDARD_SKILL_ARGUMENTS: dict[str, typ.Any] = {
    "name": {"type": "str", "required": True},
    "slug": {"type": "str"},
    "state": {
        "type": "str",
        "choices": ["present", "absent"],
        "default": "present",
    },
    "scope": {"type": "str", "choices": ["user", "project"], "default": "user"},
    "project_dir": {"type": "path"},
    "path": {"type": "path"},
    "description": {"type": "str"},
    "body": {"type": "str", "default": ""},
    "metadata": {"type": "dict", "default": {}},
}


def build_skill_frontmatter(
    params: cabc.Mapping[str, typ.Any],
    *,
    managed_fields: cabc.Mapping[str, str],
    protected_keys: cabc.Sequence[str] = (),
) -> dict[str, typ.Any]:
    """Build one skill CLI's front matter from its declared managed fields.

    A thin wrapper over :func:`build_declared_frontmatter`, kept so the skill
    declaration may pass its two fields by name rather than assembling a
    :class:`FrontmatterDefinition` at each call site.

    Parameters
    ----------
    params : Mapping[str, Any]
        Plain module parameters supplying the description and the metadata.
    managed_fields : Mapping[str, str]
        The CLI's front-matter keys mapped to the module parameter holding
        each value, in the order the keys should render.
    protected_keys : Sequence[str]
        Managed keys the operator's ``metadata`` must not replace. Empty means
        metadata may extend the mapping and override a managed key; Goose and
        DeepSeek-TUI name ``name`` and ``description`` here because their
        published schema reserves them.

    Returns
    -------
    dict[str, Any]
        The ordered front-matter mapping for the skill.

    Raises
    ------
    ValueError
        If the skill is present and supplies no usable description; the run
        boundary translates it into a failed module result.
    """  # ruff: ignore[docstring-extraneous-exception] - build_declared_frontmatter raises it.
    return build_declared_frontmatter(
        params,
        FrontmatterDefinition(
            managed_fields=managed_fields,
            protected_keys=protected_keys,
        ),
    )


def build_skill_argument_spec(spec: SkillModuleSpec) -> dict[str, typ.Any]:
    """Build the argument spec for one slug-addressed skill module.

    Every CLI declares only ``locations``, ``managed_fields`` and any extra
    arguments; the identical, ordering-sensitive schema is assembled here so a
    module cannot drift from it. ``extra_files`` is always declared because
    ``manage_skill_directory`` reads it whether or not the CLI also supplies
    its own mapping.

    Parameters
    ----------
    spec : SkillModuleSpec
        The CLI's declaration; ``optional_arguments`` supplies the entries it
        adds to the standard schema.

    Returns
    -------
    dict[str, Any]
        The complete Ansible argument specification.

    Raises
    ------
    AssertionError
        If appending the extra arguments shadowed a standard skill argument,
        which would silently change the schema a module declared.
    """  # ruff: ignore[docstring-extraneous-exception] - assertions raise it, which Pydoclint does not trace.
    extra_arguments = dict(spec.optional_arguments)
    collisions = sorted(extra_arguments.keys() & _STANDARD_SKILL_ARGUMENTS)
    assert not collisions, (  # ruff: ignore[assert] - a module-authoring error must stop import
        f"skill arguments shadow the shared schema: {collisions}"
    )
    return {
        **_STANDARD_SKILL_ARGUMENTS,
        **extra_arguments,
        "extra_files": {"type": "dict", "default": {}},
    }
