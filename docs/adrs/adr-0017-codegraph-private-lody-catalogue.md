# ADR 017: Keep Lody's catalogue private while CodeGraph reads repositories

## Status

Accepted on 2026-11-14 for issue #392. This amends the storage-root mode,
engine bind and workspace admission provisions of
[ADR 016](adr-0016-codegraph-dedicated-user.md).

## Date

2026-11-14.

## Context and problem statement

ADR 016 gave the dedicated CodeGraph UID read-only access to Lody's entire
shared data root. The managed client used the root's group-search bits to
decide whether the engine could traverse a worktree. Lody v0.111.1 and the
inspected v0.112.0 package write `workspace-catalog.json` directly under that
root. Their `ensureCatalogDir` path unconditionally chmods the parent to `0700`
on Unix. An ordinary catalogue write therefore removes the engine's search
access from a root provisioned `2750`; the client refuses a valid workspace
before it connects. The inspected package has no supported setting for a
separate catalogue directory.

The owner must keep the original `~/.lody/repos` paths, and the dedicated
engine must read source without receiving access to the owner's home or
catalogue. A migration must still compare the copied data strictly before
retiring the original tree.

## Decision

Provision the shared Lody root as `owner:lody` mode `0700`. Bind it to the
owner's original `~/.lody` path as before, but make its `repos` child the
engine's sole source grant. Provision that child as `owner:lody` mode `2750`
with read-only group and default ACL access. The root's default ACL preserves
group read and search for future repositories; its access mode stays private.
The child's setgid bit survives Lody's later chmod of the parent and gives new
repositories and worktrees the shared group. An existing `repos` child is
preserved and brought under the same ownership, mode and inherited ACL
contract. The role refuses a symlink at that anchor.

Keep `ProtectHome=tmpfs` for the engine and bind only
`{{ agent_tools_lody_shared_storage_root }}/repos` read-only to
`{{ owner_home }}/.lody/repos` in its mount namespace. The bind preserves the
paths agents use without exposing the catalogue or other files under the
owner's home. The dedicated UID receives no DAC-bypass capability, write grant
or periodic permission repair. The owner controls workspace contents; the
engine's UID is the less-trusted reader. This decision does not protect against
an owner deliberately replacing the bind source between convergence and service
restart.

The launcher continues to verify the workspace root, its Git worktree and its
group-readable ancestors under `repos` before connecting. After authenticating
the socket peer and managed unit, it reads that same running peer's mount
namespace before `cg_attach`. One unambiguous read-only bind at the original
`~/.lody/repos` target permits the private catalogue parent. If the peer has no
such bind, or its mount view is unreadable or ambiguous, the launcher retains
the older catalogue-parent search check. A stale running unit and the supported
non-shared-storage fallback therefore cannot attach a workspace the engine
cannot traverse merely because the newly rendered unit would have the bind. The
check uses the authenticated peer PID, not desired unit metadata.

For an opted-in migration, copy and prepare the original data first, then mount
and compare it against the rollback copy with the existing checksum and
destination-only checks. Verify bare repositories and retire the rollback copy
only after those checks pass. Provision a missing `repos` anchor and its ACLs
*after* that cutover: creating an empty anchor earlier would appear as
destination-only data when a catalogue-only source has no `repos` directory,
and the next run would refuse the retained rollback copy as stale. Genuine data
differences and a stale rollback copy remain refusals.

## Consequences

- Lody catalogue writes can keep their `0700` parent without interrupting
  CodeGraph's read-only repository access.
- A newly rendered unit does not make an old running engine's namespace safe;
  the launcher refuses until the engine restarts with the repository bind.
- The engine cannot read private catalogue or home files through its bind.
  Repository owners must still keep source paths readable under the shared
  group, and the launcher checks those paths before attachment.
- An opted-in migration with a catalogue but no repositories can complete;
  strict comparison still protects the original data and rollback copy.

## Related documents

- [ADR 016](adr-0016-codegraph-dedicated-user.md) retains the original
  dedicated-user decision and records this amendment.
- [CodeGraph migration guide](../migration-issue-331-codegraph-dedicated-user.md)
  describes the opt-in cutover and recovery from a retained rollback copy.
- [Users' guide](../users-guide.md) describes the managed workspace and
  operator-facing restart behaviour.
