# Architectural decision record (ADR) 0033: Remove idle scratch directories

## Status

Accepted, 2027-01-01. The `rust_cleanup` role installs an opt-in sweep that
removes named directories once they are idle, from an ordinary user account.

## Date

2027-01-01.

## Context and problem statement

Build hosts accumulate scratch directories that their producers never remove,
until the filesystem fills. The system's temporary-file ageing judges entries
one at a time by rules that cannot tell an abandoned tree from one in use. A
tool that removes whole trees by age deletes user data, and no unprivileged
process can prove that nothing is using a tree.

## Decision outcome

- A tree is judged and removed as a whole. It must be idle by both modification
  and change time at every depth, hold nothing another account owns, and show
  no sign of use: no open, mapped or working-directory handle, lock, lease,
  mount or mention on a command line or in an environment. A tree holding a Git
  repository is kept unless the operator says otherwise.
- A linked worktree is removed only if its git directory can be opened and
  holds no `locked` entry: a main repository that cannot be reached keeps it.
- `/proc` is read once for each stage of a batch, not once for each tree.
- Before the last scan of a batch, each tree is renamed within its parent, and
  the rename is journalled first. After that scan, a process can reach the tree
  only through a handle it already had, which the scan reads, or through the
  new name. The old name opens nothing.
- The change time of a candidate's own directory is kept from the first
  inspection and compared just before the rename, which the second inspection
  cannot do for it.
- Only a process that has gone is left out of a scan. Any other failure to read
  one counts it as not inspected, and failing to list processes stops the run.
- Deletion walks an inventory taken after the rename. A directory is checked
  whole before anything in it is removed, and each file again just before its
  removal.
- A run that is killed is never carried on. The next run gives what is left its
  name back, and it is judged again after a full idle period.

## Known risks and limitations

The following are accepted. Holding a lock in a tree is the way to keep it.

- The open files and working directories of processes that cannot be inspected
  are not seen: other accounts' processes, and the owner's non-dumpable ones.
- A descriptor in transit over a Unix socket is in no process's table, and a
  file registered with `io_uring` may have no descriptor. Neither is seen.
- The process list is read once for each scan. A handle passed to a process
  started after that, by one that exits before it is read, is not seen.
- A process that looks for the quarantine name in the parent directory can open
  the tree after the last scan.
- A change to the metadata of a candidate's own directory between its last
  check and its rename is not seen, nor is one made within the same tick of the
  file system's clock as the first reading.
- A write between a file's last check and its removal, a few microseconds, is
  lost. So is a write through another hard link in that window.
