"""Resolve and report the collection's slug-addressed skill resources.

Seven modules install a skill: Claude Code, Codex CLI, Cursor CLI, Factory
Droid, DeepSeek-TUI and Goose all write a directory holding ``SKILL.md``, and
``claude_code_command`` writes the single Markdown file variant. Each opens the
same way -- resolve the slug-addressed directory from the module parameters,
build the front matter, hand both to
``config_markdown.manage_directory_markdown_resource`` -- and closes with the
same result payload.

The directory resolution and the payload were written out per module, so their
wording and their reported keys were maintained by hand and drifted: some
modules reported ``state_transition`` and some did not, and the log line was
similarly uneven. Those are two independent facts about a CLI -- publishing the
key and emitting the log -- and a CLI can do either without the other. This
module owns the shared run; a CLI keeps only what is particular to it: the base
directories its skills live under, the front-matter keys it manages, and
whatever it adds to the standard result.

Those declarations, and the schema assembled from them, live in
:mod:`skill_specs` and are re-exported here so a skill module still takes
everything skill-related from the one facade it already imports.
"""

from __future__ import annotations

import dataclasses
import stat
import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule

from .config_io import _state_transition, expand_path, log_operation
from .config_markdown import manage_directory_markdown_resource, slugify
from .config_paths import resolve_slug_scoped_path
from .resource_results import addressed_resource_fields

# Re-exported for the facade rather than used here; ``as name`` records that
# the import is deliberate, so the strict dead-code gate does not read it as
# dead.
from .skill_specs import (
    SkillModuleSpec as SkillModuleSpec,
)
from .skill_specs import (
    build_skill_argument_spec as build_skill_argument_spec,
)
from .skill_specs import (
    build_skill_frontmatter as build_skill_frontmatter,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .config_types import ChangeSet


def report_skill_result(
    module: AnsibleModule,
    *,
    directory: str,
    changes: ChangeSet,
    state_transition: str | None = None,
) -> None:
    """Exit the module with the standard skill result payload.

    The payload answers the same questions for every skill CLI -- what changed,
    where it lives, and which scope and slug addressed it -- so it is built
    once here. The slug is reported as the caller addressed it, falling back to
    the name-derived form, because that is the value the directory was built
    from.

    Parameters
    ----------
    module : AnsibleModule
        The module instance; ``params`` supplies ``scope``, ``slug`` and
        ``name``, and ``exit_json`` returns the result.
    directory : str
        The resolved skill directory the caller managed.
    changes : ChangeSet
        The path-level changes the resource manager accumulated.
    state_transition : str or None
        The transition label for the reported state, computed by callers that
        track it. Only Goose and DeepSeek-TUI do, and they compute it before
        this call because they also log it; the other CLIs report
        ``changed`` alone, so the key is omitted rather than guessed.
    """
    result: dict[str, typ.Any] = {
        "changed": changes.changed,
        "directory": directory,
        "paths": changes.paths,
        **addressed_resource_fields(
            module,
            slug=module.params.get("slug") or slugify(module.params["name"]),
        ),
    }
    if state_transition is not None:
        result["state_transition"] = state_transition
    module.exit_json(**result)


def manage_skill_directory(
    module: AnsibleModule,
    *,
    directory: str,
    frontmatter: cabc.Mapping[str, typ.Any],
    extra_files: cabc.Mapping[str, str] | None = None,
) -> ChangeSet:
    """Apply the standard ``SKILL.md`` resource and report the result.

    Every skill CLI writes the same primary file with the same body parameter,
    so the resource manager call is owned here and each module supplies only
    its front matter. ``extra_files`` defaults to the module's own parameter,
    which lets ``codex_cli_skill`` pass the mapping it augments with an
    OpenAI configuration file while its peers declare nothing.

    Parameters
    ----------
    module : AnsibleModule
        The module instance; ``params`` supplies ``body``, ``state`` and, by
        default, ``extra_files``.
    directory : str
        The resolved skill directory to manage.
    frontmatter : Mapping[str, Any]
        The ordered front-matter mapping for ``SKILL.md``.
    extra_files : Mapping[str, str] or None
        Additional files to write relative to the skill directory; the
        module's ``extra_files`` parameter when omitted.

    Returns
    -------
    ChangeSet
        The path-level changes the resource manager accumulated.
    """
    return manage_directory_markdown_resource(
        module=module,
        directory=directory,
        primary_filename="SKILL.md",
        frontmatter=dict(frontmatter),
        body=module.params["body"],
        state=module.params["state"],
        extra_files=(
            dict(extra_files)
            if extra_files is not None
            else dict(module.params.get("extra_files") or {})
        ),
    )


def _fail_resolution(
    module: AnsibleModule,
    exc: ValueError,
    *,
    resolution_label: str,
) -> typ.NoReturn:
    """Report a skill-directory resolution failure with its addressing context.

    The resolver's own message names the rule that was broken; the caller adds
    the name, scope and state that were being addressed, because a play can
    manage several skills and the failure has to identify which one. The
    module's own name is deliberately absent: AnsibleModule derives it from
    ``__file__``, so on a managed host it is the generic module stub rather
    than the CLI that failed, and it would mislead more than it locates.

    Returns
    -------
    NoReturn
        Nothing. ``fail_json`` exits the module, so the annotation records
        that this call never returns to its caller.
    """
    params = module.params
    return module.fail_json(
        msg=(
            f"failed to resolve {resolution_label} directory "
            f"name={params.get('name')!r} "
            f"scope={params.get('scope')!r} "
            f"state={params.get('state')!r}: {exc}"
        )
    )


def _build_skill_payload(
    module: AnsibleModule,
    spec: SkillModuleSpec,
    build_extra_files: (
        cabc.Callable[[cabc.Mapping[str, typ.Any]], dict[str, typ.Any]] | None
    ),
) -> tuple[cabc.Mapping[str, typ.Any], dict[str, typ.Any] | None]:
    """Build the front matter and extra files, failing on invalid input.

    Returns
    -------
    tuple[Mapping[str, Any], dict[str, Any] or None]
        The front matter for ``SKILL.md`` and, when the CLI declares a builder,
        the additional files it rendered.
    """
    try:
        frontmatter = build_skill_frontmatter(
            module.params,
            managed_fields=spec.managed_fields,
            protected_keys=spec.protected_keys,
        )
        extra_files = build_extra_files(module.params) if build_extra_files else None
    except ValueError as exc:
        module.fail_json(msg=str(exc))
    return frontmatter, extra_files


def run_skill_module(
    spec: SkillModuleSpec,
    *,
    build_extra_files: (
        cabc.Callable[[cabc.Mapping[str, typ.Any]], dict[str, typ.Any]] | None
    ) = None,
) -> None:
    """Run one skill CLI end to end and exit with the standard result.

    The whole body of a skill module is the same six steps, so a CLI supplies
    only the facts in :class:`SkillModuleSpec`. The sequence lives here rather
    than in a per-CLI ``main`` so that six modules declaring the same order
    cannot drift apart in it -- the drift this module exists to end.

    Parameters
    ----------
    spec : SkillModuleSpec
        The CLI's declaration: directories, front-matter keys, argument-spec
        additions, and whether it logs or reports a state transition.
    build_extra_files : Callable[[Mapping[str, Any]], dict[str, Any]] or None
        Optional builder for the additional files to write. Codex CLI renders a
        companion ``agents/openai.yaml``; the others accept the ``extra_files``
        parameter verbatim. The builder receives the parameter mapping and
        raises ``ValueError``; this boundary converts that into
        ``module.fail_json``.
    """
    module = AnsibleModule(
        argument_spec=build_skill_argument_spec(spec),
        required_if=[list(clause) for clause in spec.required_if] or None,
        supports_check_mode=True,
    )
    try:
        directory = resolve_slug_scoped_path(
            module.params, locations=spec.locations, slugify=slugify
        )
    except ValueError as exc:
        _fail_resolution(module, exc, resolution_label=spec.resolution_label)
    try:
        existed_before = _skill_existed_before(
            directory,
            # The label is logged whenever the CLI logs, so the probe is needed
            # for a logging CLI too -- not only for one that publishes the key.
            needed=_needs_transition(spec),
        )
    except OSError as error:
        msg = f"Unable to inspect skill directory {directory!r}: {error}"
        module.fail_json(msg=msg)
        return

    transitions = _TransitionTracker(
        module,
        directory,
        spec,
        # Probed before the write: the transition describes what the run found,
        # and by the time the result is reported an absent run has already
        # removed the directory the probe was asking about.
        existed_before=existed_before,
    )
    frontmatter, extra_files = _build_skill_payload(module, spec, build_extra_files)
    changes = manage_skill_directory(
        module,
        directory=directory,
        frontmatter=frontmatter,
        extra_files=extra_files,
    )
    report_skill_result(
        module,
        directory=directory,
        changes=changes,
        state_transition=transitions.report(changes),
    )


def _needs_transition(spec: SkillModuleSpec) -> bool:
    """Report whether this CLI's transition label is used at all.

    Returns
    -------
    bool
        ``True`` when the CLI publishes the key or logs the label under an
        operation; ``False`` when neither reads it, which is when the probe
        is pure cost.
    """
    return spec.report_state_transition or spec.operation is not None


def _skill_existed_before(directory: str, *, needed: bool) -> bool:
    """Probe for a pre-existing skill directory, only when a transition is used.

    Returns
    -------
    bool
        Whether the directory already existed; always ``False`` for a CLI that
        neither logs nor reports a transition, which skips the probe entirely.

    Notes
    -----
    ``FileNotFoundError`` returns ``False``. Other ``OSError`` values propagate
    to the caller for module-level failure reporting.
    """
    if not needed:
        return False
    path = Path(expand_path(directory))
    try:
        metadata = path.stat()
    except FileNotFoundError:
        return False
    return stat.S_ISDIR(metadata.st_mode)


@dataclasses.dataclass(frozen=True, slots=True)
class _TransitionTracker:
    """Log the run and report the state transition, for the CLIs that use either.

    The two are independent: Cursor CLI, DeepSeek-TUI and Goose log under an
    operation, while only DeepSeek-TUI and Goose publish ``state_transition``.
    Computing the label once and routing it to whichever consumers exist keeps
    the log line and the reported key from disagreeing about which transition
    occurred, and keeps Cursor CLI -- which names an operation and no key --
    from being read as one of the CLIs that do neither.
    """

    module: AnsibleModule
    directory: str
    spec: SkillModuleSpec
    existed_before: bool

    def report(self, changes: ChangeSet) -> str | None:
        """Log the run and return the transition label the CLI publishes.

        Returns
        -------
        str or None
            The transition label for a CLI that publishes it, otherwise
            ``None``. A CLI that only logs still emits its log line.
        """
        if not _needs_transition(self.spec):
            return None
        transition = _state_transition(
            changed=changes.changed,
            existed_before=self.existed_before,
            state=self.module.params["state"],
        )
        if self.spec.operation is not None:
            log_operation(
                self.module,
                self.spec.operation,
                action=transition,
                path=self.directory,
                name=self.module.params["name"],
                scope=self.module.params["scope"],
                state=self.module.params["state"],
                changed=changes.changed,
                changed_paths=changes.paths,
            )
        return transition if self.spec.report_state_transition else None
