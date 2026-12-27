"""Generate the ways a role can spell a destination, for the scanner's tests.

Every draw is a choice from a short list, so generating a case costs little;
the time goes into writing the planted role and scanning it.
"""

from __future__ import annotations

import dataclasses
import json
import textwrap
import typing as typ

from hypothesis import strategies as st

HOMES = (
    "{{ ansible_env.HOME }}",
    "{{ ansible_facts['user_dir'] }}",
    "{{ ansible_facts.user_dir }}",
    "~",
)
NAMES = ("tool", "other-tool", "helper.sh")
SECTIONS = ("", "block", "rescue", "always")
# Ways to write a path that the scan can settle.
SPELLINGS = ("literal", "alias", "nested-alias", "dirname", "loop", "loop-variable")
# Ways to write one that it cannot: the destination and the role's defaults.
UNSETTLED = (
    ("{{ planted_unknown }}", ""),
    ("{{ planted_unknown }}/%s", ""),
    ("~/.local/bin/{{ planted_unknown }}", ""),
    ("~/.local/{{ planted_unknown }}/%s", ""),
    ("{{ planted_a }}/%s", 'planted_a: "{{ planted_unknown }}"\n'),
    (
        "{{ planted_a | dirname }}/%s",
        'planted_a: "~/.local/bin/{{ planted_unknown }}"\n',
    ),
    (
        "{{ planted_a }}/%s",
        'planted_a: "{{ planted_b }}"\nplanted_b: "{{ planted_a }}"\n',
    ),
    ("{{ planted_a | lower }}/%s", 'planted_a: "~/.local/bin"\n'),
    # The unsettled part sits inside the path, where it may still name a part
    # of ``~/.local/bin``.
    ("~/.{{ planted_unknown }}/bin/%s", ""),
    ("{{ ansible_env.HOME }}/.loc{{ planted_unknown }}/bin/%s", ""),
    ("~/.local/b{{ planted_unknown }}/%s", ""),
    ("/root/.{{ planted_unknown }}/%s", ""),
    ("/home/someone/{{ planted_unknown }}/bin/%s", ""),
    ("~/.{% if planted_flag %}local{% endif %}/bin/%s", ""),
    ("~/.{{ planted_a }}/bin/%s", 'planted_a: "{{ planted_unknown }}"\n'),
    # A delimiter inside a string or a literal does not end the expression.
    ("~/.local/b{{ planted_unknown | default('}}') }}/%s", ""),
    ('~/.local/b{{ planted_unknown | default("}}") }}/%s', ""),
    ("~/.local/b{{ planted_unknown | default('\\'}}') }}/%s", ""),
    ("~/.local/b{{ {'a': {'b': planted_unknown}}.a.b }}/%s", ""),
)


@dataclasses.dataclass(frozen=True, slots=True)
class Spelled:
    """A destination as a task writes it, with what the role needs for it."""

    destination: str
    defaults: str = ""
    loop: str = ""


def spell(kind: str, parent: str, name: str) -> Spelled:
    """Write ``parent/name`` in the way ``kind`` names.

    Parameters
    ----------
    kind : str
        One of ``SPELLINGS``.
    parent : str
        The directory, as a role would write it.
    name : str
        The last part of the path.

    Returns
    -------
    Spelled
        The destination with the defaults and loop it relies on.
    """
    whole = f"{parent}/{name}"
    match kind:
        case "alias":
            return Spelled("{{ planted_a }}", f'planted_a: "{whole}"\n')
        case "nested-alias":
            return Spelled(
                "{{ planted_b }}",
                f'planted_a: "{whole}"\nplanted_b: "{{{{ planted_a }}}}"\n',
            )
        case "dirname":
            return Spelled(
                f"{{{{ planted_b | dirname }}}}/{name}",
                f'planted_a: "{parent}/x"\nplanted_b: "{{{{ planted_a }}}}"\n',
            )
        case "loop":
            return Spelled(f"{parent}/{{{{ item }}}}", loop=f"['{name}']")
        case "loop-variable":
            return Spelled(
                f"{parent}/{{{{ item }}}}",
                f"planted_names: ['{name}']\n",
                '"{{ planted_names }}"',
            )
        case _:
            return Spelled(whole)


def task(module: str, arguments: dict[str, str], section: str, loop: str = "") -> str:
    """Write one task, inside ``section`` when that is not empty.

    Parameters
    ----------
    module : str
        The module's short name.
    arguments : dict[str, str]
        Its arguments.
    section : str
        ``block``, ``rescue``, ``always`` or nothing.
    loop : str, optional
        The loop, as written.

    Returns
    -------
    str
        The task as a YAML list item.
    """
    body = f"- name: Write\n  ansible.builtin.{module}:\n" + "".join(
        f"    {key}: {json.dumps(value)}\n" for key, value in arguments.items()
    )
    if loop:
        body += f"  loop: {loop}\n"
    if not section:
        return body
    return f"- name: Group\n  {section}:\n" + textwrap.indent(body, "    ")


MODE_PAIRS: typ.Final = st.permutations(("0700", "0755"))
