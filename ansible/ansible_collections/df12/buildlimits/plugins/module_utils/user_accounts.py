# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Resolve accounts and groups from a host's name service.

The user-manager decision needs two account-database facts: whether an account
exists and which groups it holds, and a group's identifier. This module holds
that adapter so a fixture can replace it with a scripted database and run the
same decision.
"""

from __future__ import annotations

import dataclasses as dc
import grp
import os
import pwd

from ansible_collections.df12.buildlimits.plugins.module_utils.query_error import (
    QueryError,
)


@dc.dataclass(frozen=True, slots=True)
class Account:
    """The account database's view of one account.

    Attributes
    ----------
    name : str
        The account name.
    uid : int or None
        The user identifier, or ``None`` when the account does not exist.
    group_ids : tuple[int, ...]
        Every group identifier the account holds, primary group first.
    """

    name: str
    uid: int | None
    group_ids: tuple[int, ...]

    @property
    def exists(self) -> bool:
        """Report whether the account exists.

        Returns
        -------
        bool
            ``True`` when the account database resolved the account.
        """
        return self.uid is not None


class SystemAccounts:
    """Resolve accounts and groups from the host's name service."""

    @staticmethod
    def account(name: str) -> Account:
        """Return the account and every group it holds.

        Parameters
        ----------
        name : str
            The account name.

        Returns
        -------
        Account
            The account's identifier and group list.

        Raises
        ------
        QueryError
            If the account exists but its group list cannot be resolved.
        """
        try:
            entry = pwd.getpwnam(name)
        except KeyError:
            return Account(name=name, uid=None, group_ids=())
        try:
            return Account(
                name=name,
                uid=entry.pw_uid,
                group_ids=tuple(os.getgrouplist(name, entry.pw_gid)),
            )
        except OSError as error:
            msg = f"cannot read the groups of account {name}: {error}"
            raise QueryError(msg) from error

    @staticmethod
    def group_id(name: str) -> int | None:
        """Return a group's identifier, or ``None`` when it does not exist.

        Parameters
        ----------
        name : str
            The group name.

        Returns
        -------
        int or None
            The identifier from the group database.
        """
        try:
            return grp.getgrnam(name).gr_gid
        except KeyError:
            return None
