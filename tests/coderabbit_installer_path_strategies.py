"""Hypothesis strategies for CodeRabbit installer path properties.

The installer accepts operator-supplied install directories in several
spellings, so the home-expansion and alias properties share one definition of
a safe path component and of a spelling that varies separators, trailing
slashes, spaces, and Unicode letters. The components exclude the exact
``.`` and ``..`` names so generated paths never ask the installer to traverse
out of a generated root.
"""

from __future__ import annotations

import typing as typ

from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from hypothesis.strategies import DrawFn

SAFE_PATH_COMPONENTS = st.text(
    alphabet=st.characters(
        whitelist_categories=("Ll", "Lu", "Nd"),
        whitelist_characters="._- ",
    ),
    min_size=1,
    max_size=12,
).filter(lambda value: value not in {".", ".."} and "/" not in value)


@st.composite
def path_spellings(draw: DrawFn) -> tuple[str, tuple[str, ...]]:
    """Return a generated path spelling and its expected components.

    Separators repeat between components and a trailing run is drawn
    independently, so the domain covers spellings both with and without a
    trailing separator. Expansion must normalise each spelling without losing
    a component.

    Returns
    -------
    tuple[str, tuple[str, ...]]
        The generated spelling and the components expansion must preserve.
    """
    components = draw(st.lists(SAFE_PATH_COMPONENTS, min_size=1, max_size=3))
    separators = draw(
        st.lists(
            st.integers(min_value=1, max_value=2),
            min_size=len(components) - 1,
            max_size=len(components) - 1,
        )
    )
    trailing_separators = draw(st.integers(min_value=0, max_value=2))
    spelling = components[0]
    for component, count in zip(components[1:], separators, strict=True):
        spelling += "/" * count + component
    return spelling + "/" * trailing_separators, tuple(components)
