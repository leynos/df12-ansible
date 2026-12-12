"""Read a locked toolchain project and judge whether its lock still holds.

A lock is only a contract while it still describes the manifest beside it.
``uv sync --locked`` refuses to resolve when the two have diverged, which
protects the gate but reports the divergence as a resolution failure — a
message about a missing distribution rather than about an edited manifest.
This module answers the same question directly and in both directions, so a
CI step can name the requirement that needs re-locking before uv is asked to
prove it the hard way, and a contract test can call the same judgement with no
network, no virtual environment and no uv process at all.

The two directions differ in kind. A requirement the manifest declares and the
lock lacks is the common case and is loud. A requirement the lock still
carries after the manifest dropped it is quieter: ``uv lock`` would remove it,
so keeping it means a pinned version can go on reaching the gate after someone
believed it was gone. Both are reported, and neither is repaired here — the
diagnostic names the command a human runs, because regenerating a lock is a
deliberate act, not a side effect of checking one.

The digests recorded alongside are what makes a run's evidence attributable:
:func:`file_digest` answers "was this the same committed resolution?", where
the probe module's fingerprint answers "were these the same libraries?". Both
use the same digest width so a reader can compare them by eye.
"""

from __future__ import annotations

import hashlib
import re
import tomllib
import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    "LockCheck",
    "Project",
    "ToolchainReportError",
    "file_digest",
    "load_project",
    "lock_check",
    "locked_versions",
    "normalize_name",
]

# The hash width every fingerprint in this family uses. blake2b with a 12-byte
# digest is short enough to paste into a notebook or a commit message and long
# enough that a collision between two versions of one repository is not a
# concern.
DIGEST_SIZE: typ.Final = 12

# A requirement written as ``name`` or ``name[extras]`` plus an optional
# specifier set, as PEP 508 spells one inside a lock's ``requires-dist`` entry.
# Only the leading name is decoded here; the extras and specifier are printed
# verbatim because normalizing them is what :func:`_canonical_requirement` is
# for.
REQUIREMENT_PATTERN: typ.Final = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)(?P<rest>\[[^\]]*\])?\s*(?P<spec>.*)$"
)


class ToolchainReportError(RuntimeError):
    """A toolchain project or its lock could not be read or corroborated."""


class Project(typ.NamedTuple):
    """A locked toolchain project: where it lives, its manifest and its lock."""

    path: Path
    manifest: dict[str, typ.Any]
    lock: dict[str, typ.Any]


class LockCheck(typ.NamedTuple):
    """The verdict on whether a lock still describes its manifest."""

    project: Path
    ok: bool
    missing: tuple[str, ...]
    extra: tuple[str, ...]
    locked_version: str | None
    manifest_version: str | None


def _project_name(manifest: dict[str, typ.Any]) -> str:
    """Return the project name a manifest declares.

    Returns
    -------
    str
        The ``[project] name``.

    Raises
    ------
    ToolchainReportError
        The manifest declares no usable name, so neither its requirements nor
        its lock entry can be located.
    """
    name = manifest.get("project", {}).get("name")
    if not isinstance(name, str) or not name:
        message = "pyproject.toml declares no [project] name"
        raise ToolchainReportError(message)
    return name


def load_project(project_directory: Path) -> Project:
    """Read a toolchain project's manifest and lock.

    Parameters
    ----------
    project_directory
        Directory holding ``pyproject.toml`` and ``uv.lock``.

    Returns
    -------
    Project
        The parsed pair, with the path resolved the way the Makefile names it.

    Raises
    ------
    ToolchainReportError
        The directory, either file, or either file's contents are unusable.
    """
    manifest_path = project_directory / "pyproject.toml"
    lock_path = project_directory / "uv.lock"
    for required in (manifest_path, lock_path):
        if not required.is_file():
            message = f"{required} is missing; the toolchain project is incomplete"
            raise ToolchainReportError(message)
    try:
        manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
        lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        message = f"{project_directory} could not be parsed: {error}"
        raise ToolchainReportError(message) from error
    return Project(path=project_directory.resolve(), manifest=manifest, lock=lock)


def _manifest_requirements(manifest: dict[str, typ.Any]) -> list[str]:
    """Return every requirement a manifest declares, in file order.

    Returns
    -------
    list[str]
        The ``project.dependencies`` entries followed by every entry of every
        ``project.optional-dependencies`` group, because a driver extra is a
        requirement the lock must carry just as much as the base set is.
    """
    project = manifest.get("project", {})
    requirements = list(project.get("dependencies", []))
    for extra_requirements in project.get("optional-dependencies", {}).values():
        requirements.extend(extra_requirements)
    return requirements


def _render_requirement(entry: dict[str, typ.Any]) -> str:
    """Render one lock requirement entry the way a manifest would spell it.

    Returns
    -------
    str
        ``name``, ``name[extras]`` or either plus the recorded specifier.
    """
    name = entry["name"]
    extras = entry.get("extras")
    rendered = f"{name}[{','.join(extras)}]" if extras else name
    specifier = entry.get("specifier")
    return f"{rendered}{specifier}" if specifier else rendered


def _locked_requirements(lock: dict[str, typ.Any], name: str) -> list[str]:
    """Return the requirements a lock records for its own root package.

    Returns
    -------
    list[str]
        Each entry of the root package's ``requires-dist`` metadata, rendered
        the way a manifest spells the same requirement.

    Raises
    ------
    ToolchainReportError
        The lock records no virtual root package under that name, which means
        the lock and the manifest do not describe the same project at all.
    """
    for package in lock.get("package", []):
        if package.get("name") == name and "virtual" in package.get("source", {}):
            requires = package.get("metadata", {}).get("requires-dist", [])
            return [_render_requirement(entry) for entry in requires]
    message = f"uv.lock records no virtual root package named {name!r}"
    raise ToolchainReportError(message)


def _canonical_requirement(requirement: str) -> str:
    """Normalize a requirement for set comparison.

    A manifest may spell ``molecule-plugins[podman]>=26,<27`` where the lock
    records the same requirement with different spacing; only the distribution
    name, the extras and the specifier are compared, and the extras are sorted
    so ordering is never the reason a check fails.

    Returns
    -------
    str
        The canonical form used on both sides of the comparison.
    """
    match = REQUIREMENT_PATTERN.match(requirement.strip())
    if match is None:
        return requirement.strip()
    name = normalize_name(match.group("name"))
    extras = match.group("rest") or ""
    if extras:
        inner = extras.strip("[]").split(",")
        extras = "[" + ",".join(sorted(part.strip() for part in inner if part)) + "]"
    specifier = "".join(match.group("spec").split())
    return f"{name}{extras}{specifier}"


def _root_locked_version(project: Project) -> str | None:
    """Return the version the lock records for the project's own package.

    Returns
    -------
    str | None
        The recorded version, or ``None`` when the lock has no entry for it.
    """
    name = _project_name(project.manifest)
    for package in project.lock.get("package", []):
        if package.get("name") == name:
            return str(package.get("version"))
    return None


def lock_check(project: Project) -> LockCheck:
    """Judge whether a lock still carries every requirement of its manifest.

    A lock is stale in two directions and both matter. A requirement added to
    the manifest but absent from the lock is the usual one: ``uv sync
    --locked`` refuses it, but this check names the missing requirement rather
    than leaving a resolution error to be decoded. A requirement still in the
    lock but removed from the manifest is the quieter one: ``uv lock`` would
    drop it, so leaving it means the lock no longer describes the intent, and
    a version it pins could keep reaching the gate after someone believed it
    was gone.

    Parameters
    ----------
    project
        The parsed project to check.

    Returns
    -------
    LockCheck
        The verdict, naming the divergent requirements on both sides.
    """
    name = _project_name(project.manifest)
    declared = {
        _canonical_requirement(requirement)
        for requirement in _manifest_requirements(project.manifest)
    }
    locked = {
        _canonical_requirement(requirement)
        for requirement in _locked_requirements(project.lock, name)
    }
    manifest_version = project.manifest.get("project", {}).get("version")
    return LockCheck(
        project=project.path,
        ok=declared == locked,
        missing=tuple(sorted(declared - locked)),
        extra=tuple(sorted(locked - declared)),
        locked_version=_root_locked_version(project),
        manifest_version=str(manifest_version) if manifest_version else None,
    )


def normalize_name(name: str) -> str:
    """Return *name* in the PEP 503 normalized form.

    The lock and the installed metadata disagree on spelling for the same
    project — a lock records the name the index published, which may be
    ``PyYAML``, while metadata may report ``pyyaml`` — so both sides are
    normalized before they are compared.

    Returns
    -------
    str
        Lower-cased, with runs of ``-``, ``_`` and ``.`` collapsed to one
        ``-``.
    """
    return re.sub(r"[-_.]+", "-", name).lower()


def locked_versions(project: Project) -> dict[str, str]:
    """Return every distribution the lock names, by normalized name.

    Every entry is returned, including those a uv lock records only for
    another interpreter or another driver extra. The caller compares an
    installed set against this mapping, and a lock entry that is not installed
    is the ordinary case; making that decision here would hide which entries a
    caller chose to ignore.

    Returns
    -------
    dict[str, str]
        ``normalized name -> version``, covering the root package as well as
        every dependency.
    """
    return {
        normalize_name(package["name"]): str(package.get("version"))
        for package in project.lock.get("package", [])
    }


def file_digest(path: Path) -> str | None:
    """Return a short digest of a file's bytes, or ``None`` if it is absent.

    Only absence is recorded as absence. A file that exists but cannot be read
    -- a permission error, a directory where a file belongs, a failing disk --
    is a fault on the host, and reporting it as "no lock" would misdescribe
    the run, so it is raised for the command boundary to report.

    Returns
    -------
    str | None
        The digest, or ``None`` when the file does not exist.

    Raises
    ------
    ToolchainReportError
        The file exists but could not be read.
    """
    try:
        payload = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        message = f"cannot read {path}: {error.strerror or error}"
        raise ToolchainReportError(message) from error
    return hashlib.blake2b(payload, digest_size=DIGEST_SIZE).hexdigest()
