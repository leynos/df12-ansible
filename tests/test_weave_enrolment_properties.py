"""Property tests for the Weave role's user-wide enrolment invariants.

Example tests pin named scenarios; these state the invariants over the open
input space. Extension validation and block rendering are evaluated cheaply
through the role's own Jinja, while the legacy-removal predicate is exercised
through the typed utility the role now calls. One bounded
property converges the real tasks over arbitrary operator-owned attributes,
which is the only way to prove the shared file is preserved byte-for-byte and
repaired exactly; it is kept to a few examples because each converge runs
Ansible.
"""

import tempfile
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    weave_attributes,
)
from hypothesis import given, settings
from hypothesis import strategies as st
from test_weave_enrolment_utils import OwnerHome, managed_block, remove_managed_block
from test_weave_role_utils import (
    rendered_block,
    role_variables,
    validation_passes,
)

EXTENSION_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789_+-"
# Data, Markdown and lock files the role must refuse user-wide (ADR 011).
REFUSED = typ.cast(
    "list[str]", role_variables()["weave_global_merge_refused_extensions"]
)
# Spell-checker-neutral operator attributes that never mention ``merge=weave``.
OPERATOR_LINE = st.from_regex(
    r"[a-z]{1,6}/\*\.[a-z]{1,4} (text|binary|eol=lf|-diff|linguist-generated)",
    fullmatch=True,
)

# Allowed extensions that are not in the role default, so a converge proves the
# operator-supplied list rather than the defaults. ``c++`` exercises ``+``.
CUSTOM_EXTENSIONS = st.lists(
    st.sampled_from(["go", "rb", "c", "h", "java", "kt", "swift", "c++"]),
    min_size=1,
    max_size=3,
    unique=True,
)

valid_extension = st.text(EXTENSION_ALPHABET, min_size=1, max_size=8).filter(
    lambda extension: extension not in REFUSED
)
valid_extensions = st.lists(valid_extension, min_size=1, max_size=8)
bad_extension = st.one_of(
    st.sampled_from(REFUSED),
    st
    .text(EXTENSION_ALPHABET, min_size=1, max_size=6)
    .map(str.upper)
    .filter(lambda extension: extension != extension.lower()),
    st.builds(
        "{}{}".format,
        st.text(EXTENSION_ALPHABET, max_size=4),
        st.sampled_from([" ", "*", "/", "\n", ".", "=", "#"]),
    ),
    st.just(""),
)


# No deadline: each example does file work, so its time tracks machine load.
@settings(deadline=None)
@given(extensions=valid_extensions)
def test_validation_accepts_every_bare_lower_case_source_extension(
    extensions: list[str],
) -> None:
    """Any non-empty list of bare, lower-case, unrefused extensions must pass."""
    assert validation_passes(extensions), (
        f"{extensions!r} is a reviewed enrolment and must pass validation"
    )


# No deadline: each example does file work, so its time tracks machine load.
@settings(deadline=None)
@given(
    extensions=valid_extensions,
    bad=bad_extension,
    position=st.integers(min_value=0, max_value=8),
)
def test_validation_rejects_any_list_holding_one_bad_extension(
    extensions: list[str], bad: str, position: int
) -> None:
    """One refused, upper-case, empty or pattern-like entry must fail the list."""
    polluted = [*extensions]
    polluted.insert(min(position, len(polluted)), bad)
    assert not validation_passes(polluted), (
        f"{polluted!r} holds {bad!r}, which must never reach the attributes file"
    )


# No deadline: each example does file work, so its time tracks machine load.
@settings(deadline=None)
@given(extensions=valid_extensions)
def test_block_renders_one_activation_line_per_extension_in_order(
    extensions: list[str],
) -> None:
    """The managed block must hold only the enrolment, one line per entry."""
    assert rendered_block(extensions) == [f"*.{e} merge=weave" for e in extensions], (
        "the block must render exactly the enrolment, in order, with no extras"
    )


@given(extensions=valid_extensions, legacy=st.sampled_from(["rs", "py", "md", "json"]))
def test_legacy_removal_runs_exactly_when_the_line_is_not_a_valid_enrolment(
    extensions: list[str], legacy: str
) -> None:
    """A legacy line is spared only while its extension is enrolled and allowed."""
    removable = weave_attributes.removable_extensions([legacy], extensions, REFUSED)
    assert (legacy in removable) is (legacy not in extensions or legacy in REFUSED), (
        f"legacy *.{legacy} removal is wrong for enrolment {extensions!r}"
    )


@settings(max_examples=3, deadline=None)
@given(
    extensions=CUSTOM_EXTENSIONS,
    operator_lines=st.lists(OPERATOR_LINE, max_size=4, unique=True),
)
def test_converge_enrols_generated_extensions_and_repairs_exactly(
    extensions: list[str], operator_lines: list[str]
) -> None:
    """A real converge must enrol any allowed list, preserve operator lines, and repair.

    Idempotence and repair have named scenarios; this states them over generated
    extension lists and operator content. A converge costs seconds, so the
    property stays small: three converges per example, three examples.
    """
    operator_text = "".join(f"{line}\n" for line in operator_lines)
    expected = operator_text + managed_block(tuple(extensions))
    with tempfile.TemporaryDirectory(prefix="weave-property-") as scratch:
        owner = OwnerHome(Path(scratch))
        if operator_text:
            owner.default_attributes.parent.mkdir(parents=True)
            owner.default_attributes.write_text(operator_text, encoding="utf-8")
        first = owner.converge(extensions=extensions)
        assert first.returncode == 0, first.output
        assert owner.default_attributes.read_text(encoding="utf-8") == expected, (
            "operator lines must be preserved and exactly the managed block appended"
        )
        probe = owner.repository("probe")
        for extension in extensions:
            assert owner.merge_attribute(probe, f"probe.{extension}") == "weave", (
                f"*.{extension} must resolve to weave in an attribute-free repository"
            )
        again = owner.converge(extensions=extensions)
        assert again.returncode == 0, again.output
        assert again.changed_count == 0, "a converged home must not change"
        assert owner.default_attributes.read_text(encoding="utf-8") == expected, (
            "a no-op reconverge must leave the file byte-identical"
        )
        owner.default_attributes.write_text(
            remove_managed_block(expected), encoding="utf-8"
        )
        repaired = owner.converge(extensions=extensions)
        assert repaired.returncode == 0, repaired.output
        assert owner.default_attributes.read_text(encoding="utf-8") == expected, (
            "removing the managed block by hand must be repaired exactly"
        )
