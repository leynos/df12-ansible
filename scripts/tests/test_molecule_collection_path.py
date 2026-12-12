"""Contract tests for deciding which roots an installed collection is read from.

This is a subject in its own right, decided before anything is looked for. The
collection path is declared as text — an environment variable, or the recipe's
fallback — while the search that follows needs directories at a known depth. An
entry may name an ``ansible_collections`` directory or the directory holding
one, and a blank entry must vanish without reordering the rest, because the
position a root occupies is what the record reports as its source.

Nothing here touches the filesystem or the loader. The tests that read a
collection *from* these roots, and ask Ansible which copy it would use, live in
:mod:`test_molecule_collection_record`.
"""

from __future__ import annotations

from pathlib import Path

import molecule_collection_record as collections
import pytest


class TestCollectionRoots:
    """An entry may name a collection directory or the directory holding one."""

    @pytest.mark.parametrize(
        ("declared", "expected"),
        [
            (
                "/srv/collections/ansible_collections",
                "/srv/collections/ansible_collections",
            ),
            ("~/.ansible/collections", "~/.ansible/collections/ansible_collections"),
        ],
    )
    def test_an_entry_gains_the_collection_directory_only_when_it_lacks_one(
        self, declared: str, expected: str
    ) -> None:
        """An entry naming the collection directory is used as written."""
        roots = collections.collection_roots({"ANSIBLE_COLLECTIONS_PATH": declared})

        assert roots == [Path(expected).expanduser()], (
            "an entry must be normalized to the directory the loader searches"
        )

    def test_the_default_path_mirrors_the_recipe_order(self) -> None:
        """The fallback order is the one the recipe itself searches."""
        roots = collections.collection_roots({})

        assert [root.name for root in roots] == ["ansible_collections"] * 3, (
            "every default root must be an ansible_collections directory"
        )
        assert roots[0] == Path("ansible/ansible_collections"), (
            "the in-repository root must come first"
        )
        assert roots[1] == Path.home() / ".ansible/collections/ansible_collections", (
            "the user's Galaxy root must come second"
        )

    def test_blank_entries_are_dropped_without_shifting_the_order(self) -> None:
        """A blank entry must not be searched at, nor reorder the rest."""
        roots = collections.collection_roots({
            "ANSIBLE_COLLECTIONS_PATH": "/first/ansible_collections: :/third"
        })

        assert roots == [
            Path("/first/ansible_collections"),
            Path("/third/ansible_collections"),
        ], "blank entries must be dropped without reordering the rest"
