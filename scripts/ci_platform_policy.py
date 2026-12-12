"""What a scenario's platform declaration must say for its image to be pulled.

Policy over a parsed mapping, and nothing else. The tree this came from, the
YAML that produced it and the file that could not be read all belong to
:mod:`ci_scenario_images`; everything here is a judgement about one platform
entry that is already in memory, so it can be exercised without a filesystem
at all.

Three things are refused, and each refusal is the measurement staying honest
rather than a preference. A platform that is not a mapping, or declares no
image, cannot name a pull. A platform Molecule would build pays ``podman
build`` inside scenario time, which is the cost this measurement exists to
separate out, so its image is not a pull and counting it as one would
understate the lane. An image carrying an unexpanded template delimiter cannot
be pulled before the scenario that renders it runs, so pulling it ahead is not
possible and reporting it as pulled would be false.

The errors raised are :class:`ci_scenario_images.ScenarioImageError`, because a
caller reading a tree cannot usefully tell a malformed file from a malformed
declaration inside it: both mean the tree cannot be measured.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

__all__ = ["ScenarioImageError", "platform_image"]


class ScenarioImageError(RuntimeError):
    """A scenario tree could not be read, or declares an unusable image.

    One error for both halves deliberately. A caller measuring a tree cannot
    act differently on a file it could not parse and on a platform entry that
    declares nothing pullable: either way the tree cannot be measured, and the
    message says which it was. It is defined here rather than beside the tree
    reader because the policy is the leaf: it judges a mapping and imports
    nothing of its own.
    """

# An unexpanded Jinja delimiter, in any of its three opening forms.
TEMPLATE_DELIMITERS: typ.Final = ("{{", "{%", "{#")


def _declared_image(platform: object, path: Path) -> str:
    """Read the image text one platform declares.

    Parameters
    ----------
    platform
        One entry of a scenario's ``platforms`` list.
    path
        The scenario the entry came from, used in any error raised.

    Returns
    -------
    str
        The declared reference, trimmed. What Podman is given is what is
        returned: a padded reference is not a second image, and the padding is
        not part of the name.

    Raises
    ------
    ScenarioImageError
        When the platform is not a mapping, or declares no usable image.
    """
    match platform:
        case {"image": str() as image} if image.strip():
            return image.strip()
        case dict():
            message = f"{path}: platform {platform.get('name')!r} declares no image"
            raise ScenarioImageError(message)
        case _:
            message = f"{path}: each platform must be a mapping, got {platform!r}"
            raise ScenarioImageError(message)


def _require_prebuilt(platform: cabc.Mapping[str, object], path: Path) -> None:
    """Refuse a platform whose image Molecule would build.

    Only a pull is measured. A platform Molecule builds pays ``podman build``
    inside scenario time, which is exactly the cost this measurement exists to
    separate out, so its image is not a pull and reporting it as one would
    understate the lane. The declaration is required to be an explicit
    ``true`` rather than merely not ``false``: what an omitted key means is the
    driver's business and has changed with it, so a platform that leaves it out
    cannot be said to be pre-built, and every scenario in this repository
    declares it.

    Parameters
    ----------
    platform
        One entry of a scenario's ``platforms`` list, already known to be a
        mapping.
    path
        The scenario the entry came from, used in any error raised.

    Raises
    ------
    ScenarioImageError
        When the platform omits ``pre_build_image`` or declares anything other
        than ``true``.
    """
    name = platform.get("name")
    if "pre_build_image" not in platform:
        message = (
            f"{path}: platform {name!r} omits pre_build_image; only a pulled "
            "image is measured, so a platform must declare it true"
        )
        raise ScenarioImageError(message)
    mode = platform["pre_build_image"]
    if mode is not True:
        message = (
            f"{path}: platform {name!r} declares pre_build_image {mode!r}; "
            "Molecule would build the image and the build is not a pull"
        )
        raise ScenarioImageError(message)


def platform_image(platform: object, path: Path) -> str:
    """Read the image one platform declares.

    Parameters
    ----------
    platform
        One entry of a scenario's ``platforms`` list.
    path
        The scenario the entry came from, used in any error raised.

    Returns
    -------
    str
        The declared image reference.

    Raises
    ------
    ScenarioImageError
        When the platform declares no usable image, declares one carrying an
        unexpanded template delimiter, which cannot be pulled before the
        scenario that renders it runs, or does not declare itself pre-built.
    """
    image = _declared_image(platform, path)
    _require_prebuilt(typ.cast("cabc.Mapping[str, object]", platform), path)
    if any(delimiter in image for delimiter in TEMPLATE_DELIMITERS):
        message = f"{path}: image {image!r} is templated and cannot be pulled ahead"
        raise ScenarioImageError(message)
    return image
