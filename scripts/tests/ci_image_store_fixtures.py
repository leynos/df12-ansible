"""Shared fixtures for the Molecule image-pull measurement's tests.

The discovery and the report are tested against a controlled scenario tree; the
measurement and the store are tested against a store that answers from a script
and a stand-in executable. All four need the same handful of builders, so they
live here rather than in whichever module happened to need them first.
"""

from __future__ import annotations

import stat
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

from ci_podman_store import ImageRecord

ROCKY = "quay.io/rockylinux/rockylinux:10"
ROCKY_INIT = "quay.io/rockylinux/rockylinux:10-ubi-init"
MEBIBYTE = 1024**2


def write_scenario(root: Path, role: str, images: cabc.Sequence[str]) -> Path:
    """Write one scenario declaring the given images.

    Parameters
    ----------
    root
        The tree to write into.
    role
        The role whose scenario is written; it also names each platform.
    images
        The images the scenario's platforms declare.

    Returns
    -------
    Path
        The scenario configuration that was written.
    """
    scenario = root / role / "molecule" / "rocky10"
    scenario.mkdir(parents=True)
    platforms = "\n".join(
        f"  - name: {role}-{index}\n    image: {image}\n    pre_build_image: true"
        for index, image in enumerate(images)
    )
    path = scenario / "molecule.yml"
    path.write_text(f"---\nplatforms:\n{platforms}\n", encoding="utf-8")
    return path


class FakeStore:
    """An image store that answers from a script rather than a registry.

    The measurement is a sequence as much as a set of figures: every image is
    pulled, and the store is read once, afterwards. A stand-in that only
    returned sizes could not tell a measurement that read the store last from
    one that read it first and reported the pulls as free, so this one records
    the order as well as the calls.

    Attributes
    ----------
    pulled : tuple[str, ...]
        Every image passed to :meth:`pull`, in the order it was passed. Repeat
        pulls of one image appear once per call, so a measurement that pulled
        an image twice is visible.
    listings : int
        How many times :meth:`image_records` was called. The measurement reads
        the store once; a second reading is a defect whether or not it changes
        the figures.
    pulls_at_listing : int or None
        How many pulls had happened when the store was last read, and ``None``
        while it has not been read. A reading taken before the pulls finished
        would report a store the scenarios never start from.
    """

    def __init__(self, sizes: cabc.Mapping[str, int]) -> None:
        """Bind the store to the sizes it reports.

        Parameters
        ----------
        sizes
            The size in bytes this store reports for each image reference. It
            is copied, so a caller that mutates its own mapping afterwards
            does not change what the store answers, and an image absent from
            it is absent from the store: that is how a pull that did not leave
            its image behind is driven.
        """
        self._records = {
            image: ImageRecord(
                size_bytes=size,
                image_id=f"{index + 1:064x}",
                digest=f"sha256:{index + 1:064x}",
            )
            for index, (image, size) in enumerate(sizes.items())
        }
        self.pulled: tuple[str, ...] = ()
        self.listings = 0
        self.pulls_at_listing: int | None = None

    def pull(self, image: str) -> None:
        """Record one pull and return, without touching a registry.

        Every pull succeeds. A refused pull is driven through the real store
        against the stand-in executable, where the failure has Podman's own
        status and message; here the point is the order.

        Parameters
        ----------
        image
            The reference the measurement asked for, appended to
            :attr:`pulled`.
        """
        self.pulled = (*self.pulled, image)

    def image_records(self) -> cabc.Mapping[str, ImageRecord]:
        """Report scripted sizes and identities, recording the listing time.

        The call is counted in :attr:`listings` and the number of pulls so far
        is recorded in :attr:`pulls_at_listing`, so a test can assert that the
        store was read once and read last.

        Returns
        -------
        cabc.Mapping[str, ImageRecord]
            The records this store was built with, as a fresh mapping each
            call: a caller that mutates the result cannot change a later read.
        """
        self.listings += 1
        self.pulls_at_listing = len(self.pulled)
        return dict(self._records)


def fake_podman(path: Path, listing: str, *, pull_status: int = 0) -> Path:
    """Write an executable stand-in for Podman.

    Parameters
    ----------
    path
        Where to write the stand-in.
    listing
        The text it prints for any command other than ``pull``.
    pull_status
        The status its ``pull`` exits with; a non-zero value also writes a
        line to standard error, as Podman would.

    Returns
    -------
    Path
        The path written, made executable.
    """
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "command = sys.argv[1]\n"
        "if command == 'pull':\n"
        f"    status = {pull_status}\n"
        "    if status:\n"
        "        sys.stderr.write('pull refused\\n')\n"
        "    raise SystemExit(status)\n"
        f"sys.stdout.write({listing!r})\n",
        encoding="utf-8",
    )
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path
