"""Install the pinned ``promtool`` and print its path.

``make rules-check`` validates the CodeGraph alert rules with the same
``promtool`` every time, so a rule that passes locally passes in CI. The
release archive is downloaded from the Prometheus project, its SHA-256 is
checked against the digest committed below *before* anything is extracted, and
only the ``promtool`` binary is taken from it. A binary already installed at the
versioned path is trusted and reused, so a normal run makes no network request.

Update :data:`VERSION` and :data:`SHA256` together from the release's
``sha256sums.txt``.
"""

from __future__ import annotations

import argparse
import hashlib
import pathlib
import platform
import shutil
import sys
import tarfile
import tempfile
import typing as typ
import urllib.request

if typ.TYPE_CHECKING:
    import collections.abc as cabc

VERSION = "3.16.0"
SHA256 = {
    "amd64": "68727009472a2c02e1ff7f062fd5b3e637285bffc8fc2d340c76fb449d6e0f34",
    "arm64": "fd8571b8162f4020232d886f17340bcf92e1722985ae3b4c1d096157826c0fbe",
}
MACHINES = {"x86_64": "amd64", "aarch64": "arm64"}
URL = (
    "https://github.com/prometheus/prometheus/releases/download/"
    "v{version}/prometheus-{version}.linux-{arch}.tar.gz"
)
DOWNLOAD_TIMEOUT_SECONDS = 120
CHUNK_BYTES = 1 << 20


class PromtoolError(RuntimeError):
    """The pinned promtool could not be provided."""


def architecture(machine: str) -> str:
    """Map ``platform.machine()`` onto the release asset's architecture.

    Parameters
    ----------
    machine : str
        The machine name, such as ``x86_64``.

    Returns
    -------
    str
        ``amd64`` or ``arm64``.

    Raises
    ------
    PromtoolError
        If no release is pinned for ``machine``.

    Examples
    --------
    >>> architecture("aarch64")
    'arm64'
    """
    try:
        return MACHINES[machine]
    except KeyError:
        message = f"no promtool release is pinned for architecture {machine!r}"
        raise PromtoolError(message) from None


def sha256_of(path: pathlib.Path) -> str:
    """Hash a file without reading it into memory at once.

    Returns
    -------
    str
        The lower-case hexadecimal SHA-256 digest.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, destination: pathlib.Path) -> None:
    """Fetch ``url`` into ``destination`` with a bounded request time."""
    with (
        urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response,  # ruff: ignore[suspicious-url-open-usage] - fixed https URL.
        destination.open("wb") as handle,
    ):
        shutil.copyfileobj(response, handle, CHUNK_BYTES)


def extract_promtool(
    archive: pathlib.Path, destination: pathlib.Path, arch: str
) -> None:
    """Copy only ``promtool`` out of a verified archive.

    Raises
    ------
    PromtoolError
        If the archive does not hold a regular ``promtool`` member.
    """
    member = f"prometheus-{VERSION}.linux-{arch}/promtool"
    with tarfile.open(archive, "r:gz") as bundle:
        try:
            source = bundle.extractfile(member)
        except KeyError:
            source = None
        if source is None:
            message = f"{member} is not a regular file in the release archive"
            raise PromtoolError(message)
        with source, destination.open("wb") as handle:
            shutil.copyfileobj(source, handle, CHUNK_BYTES)
    destination.chmod(0o755)


def ensure(
    directory: pathlib.Path,
    machine: str,
    fetch: cabc.Callable[[str, pathlib.Path], None] = download,
) -> pathlib.Path:
    """Return the pinned ``promtool``, installing it if it is absent.

    Parameters
    ----------
    directory : pathlib.Path
        Root of the repository-local tool directory.
    machine : str
        The host's machine name.
    fetch : callable
        Downloads a URL to a path; injectable so tests need no network.

    Returns
    -------
    pathlib.Path
        The executable ``promtool``.

    Raises
    ------
    PromtoolError
        If the architecture is unsupported or the archive fails verification.
    """
    arch = architecture(machine)
    target = directory / VERSION / "promtool"
    if target.is_file():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as scratch:
        archive = pathlib.Path(scratch) / "release.tar.gz"
        fetch(URL.format(version=VERSION, arch=arch), archive)
        actual = sha256_of(archive)
        if actual != SHA256[arch]:
            message = (
                f"promtool {VERSION} archive checksum {actual} does not match the "
                f"pinned {SHA256[arch]}; nothing was installed"
            )
            raise PromtoolError(message)
        staged = pathlib.Path(scratch) / "promtool"
        extract_promtool(archive, staged, arch)
        staged.replace(target)
    return target


def main(argv: cabc.Sequence[str]) -> int:
    """Install the pinned promtool and print its path.

    Returns
    -------
    int
        0 on success, 1 with one diagnostic line on standard error otherwise.
    """
    parser = argparse.ArgumentParser(prog="ensure_promtool")
    parser.add_argument("--directory", required=True, type=pathlib.Path)
    namespace = parser.parse_args(argv)
    try:
        path = ensure(namespace.directory, platform.machine())
    except (PromtoolError, OSError) as error:
        print(f"ensure_promtool: {error}", file=sys.stderr)
        return 1
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
