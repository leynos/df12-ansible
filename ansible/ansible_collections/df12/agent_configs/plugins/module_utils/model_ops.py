"""Select and update Factory Droid custom model entries.

The Factory model module owns this utility; reuse it only for the same
customModels list contract.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from .config_types import ConfigurationMapping, ConfigurationValue


def model_index(custom_models: list[ConfigurationValue], model: str) -> int | None:
    """Find a custom model by its identifier.

    Returns
    -------
    int | None
        The matching index, or ``None`` when no model matches.
    """
    for index, item in enumerate(custom_models):
        if isinstance(item, dict) and item.get("model") == model:
            return index
    return None


class CustomModelOptions(typ.TypedDict):
    """Keyword options for a Factory custom-model update."""

    model: str
    desired: ConfigurationMapping | None
    state: str


def _update_custom_models(
    custom_models: list[ConfigurationValue], options: CustomModelOptions
) -> tuple[bool, ConfigurationMapping | None]:
    """Apply one model selection and return its change flag and effective entry.

    Returns
    -------
    tuple[bool, dict[str, Any] | None]
        Whether the model list changed and the effective selected entry.
    """
    index = model_index(custom_models, options["model"])
    desired = options["desired"]
    if options["state"] == "present":
        if index is None:
            custom_models.append(desired)
            return True, desired
        if custom_models[index] != desired:
            custom_models[index] = desired
            return True, desired
    elif index is not None:
        removed = custom_models.pop(index)
        return True, removed if isinstance(removed, dict) else None
    return False, desired
