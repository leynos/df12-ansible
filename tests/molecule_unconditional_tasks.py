"""Say which tasks of a Molecule playbook every host is sure to run.

:mod:`molecule_playbook_tasks` reads the plays. This module holds the policy over
them: which hosts, tags, loops and conditions leave room for a task to be
skipped. Nothing is evaluated, so any condition counts as one that could be
false.
"""

from pathlib import Path

from molecule_playbook_tasks import (
    PLAY_SECTIONS,
    Play,
    nested_task_sections,
    plays,
    task_mappings,
)

# Ansible runs ``never`` only on request; Molecule always skips the other two.
SKIPPING_TAGS = frozenset({"never", "notest", "molecule-notest"})
# A loop may have no items, and ``with_*`` is its older spelling.
LOOP_KEYS = ("loop", "with_")
# The only pattern that is sure to name every host, without an inventory.
EVERY_HOST = "all"


def _is_skippable(entry: dict[str, object]) -> bool:
    """Return whether a condition, a loop or a tag on *entry* could skip it.

    Returns
    -------
    bool
        True for any ``when`` or loop, which are not evaluated, for a tag in
        :data:`SKIPPING_TAGS`, whether the tags are a list or a comma-separated
        string, and for ``run_once``, which skips every host but one.
    """
    tags = entry.get("tags", ())
    names = tags if isinstance(tags, list) else str(tags).split(",")
    return (
        "when" in entry
        or "run_once" in entry
        or any(key.startswith(LOOP_KEYS) for key in entry)
        or not SKIPPING_TAGS.isdisjoint(str(name).strip() for name in names)
    )


def _reaches_every_host(play: Play) -> bool:
    """Return whether every host is sure to start *play*.

    Returns
    -------
    bool
        True when the play says ``hosts: all`` and nothing on it, or on an
        import that leads to it, could skip it.
    """
    entries = (play.keywords, *play.imports)
    return play.keywords.get("hosts") == EVERY_HOST and not any(
        _is_skippable(entry) for entry in entries
    )


def unconditional_tasks(path: Path) -> list[dict[str, object]]:
    """Return the tasks that an ordinary run of a playbook cannot skip.

    Parameters
    ----------
    path
        Playbook to parse.

    Returns
    -------
    list[dict[str, object]]
        The tasks that stand directly in a play for every host (``hosts:
        all``), where neither they, the play nor an import that leads to it has
        a ``when``, a loop, ``run_once`` or a tag that is skipped. A task inside
        a ``block`` is left out, because an earlier failure there can skip it.
    """
    return [
        task
        for play in plays(path)
        if _reaches_every_host(play)
        for section in PLAY_SECTIONS
        for task in task_mappings(play.keywords.get(section), play.source)
        if not _is_skippable(task) and not nested_task_sections(task)
    ]
