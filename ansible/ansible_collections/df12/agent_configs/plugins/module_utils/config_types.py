"""Provide collection-owned types configuration helpers."""

from __future__ import annotations

import datetime as dt
import typing as typ

type ConfigurationScalar = str | int | float | bool | None


type ConfigurationValue = (
    ConfigurationScalar | list[ConfigurationValue] | dict[str, ConfigurationValue]
)


type ConfigurationMapping = dict[str, ConfigurationValue]


type TomlScalar = ConfigurationScalar | dt.date | dt.datetime | dt.time


type TomlValue = TomlScalar | list[TomlValue] | dict[str, TomlValue]


type TomlMapping = dict[str, TomlValue]


class ChangeSet:
    """Collect path-level changes for multi-file module operations."""

    def __init__(self) -> None:
        """Create an empty change accumulator."""
        self.changed = False
        self.paths: list[str] = []
        self.details: ConfigurationMapping = {}

    def note(
        self,
        *,
        changed: bool,
        path: str | None = None,
        **details: ConfigurationValue,
    ) -> None:
        """Record a changed path and optional diagnostic details."""
        if changed:
            self.changed = True
            if path and path not in self.paths:
                self.paths.append(path)
        if details:
            self.details.update(details)


class ConfigModule(typ.Protocol):
    """Minimal module boundary shared by Ansible and registry proxies.

    Configuration helpers consume only check-mode state and failure reporting.
    Logging remains optional and is detected at runtime by ``log_operation``.
    """

    @property
    def check_mode(self) -> bool:
        """Whether mutation must be planned without writing.

        Returns
        -------
        bool
            The module's dry-run state.
        """
        ...

    def fail_json(self, msg: str, **kwargs: object) -> typ.NoReturn:
        """End the module with an Ansible failure result.

        Parameters
        ----------
        msg
            The explanatory failure message.
        **kwargs
            Additional failure fields.
        """
        ...
