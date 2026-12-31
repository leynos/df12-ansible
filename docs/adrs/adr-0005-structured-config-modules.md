# ADR-005: Structured config modules and registry coordination

- **Status:** Accepted
- **Date:** 2026-06-09

## Context

The `df12.agent_configs` collection provisions configuration for several agent
command-line tools. Much of that configuration lives in structured files:
Claude Code reads `~/.claude/settings.json`, Codex CLI reads
`~/.codex/config.toml`, and Codex subagents are TOML documents under
`~/.codex/agents/`. These files are owned jointly by the operator and the
provisioning automation: a human may hand-edit them, and several unrelated
playbook tasks may each manage a different key within the same file.

The obvious Ansible primitives do not fit this shape well:

- `ansible.builtin.lineinfile` and `ansible.builtin.blockinfile` treat the file
  as raw text. They cannot address a nested key such as `env.RUSTC_WRAPPER`
  without brittle regular expressions, and a marked block claims a whole region
  of the file, so two tasks managing two keys in one file collide.
- `ansible.builtin.template` and `ansible.builtin.copy` own the entire file.
  They overwrite operator edits and any key managed by another task, which
  breaks the joint-ownership assumption above.
- `ansible.builtin.ini_file` understands key/section structure but only for INI
  syntax, which is neither JSON nor TOML and cannot express the nested tables
  and arrays these tools require.

The Codex subagent case adds a second constraint. A subagent is not a single
file: it is a per-subagent TOML document **and** a matching `[agents.<slug>]`
entry in the Codex `config.toml` registry. Codex only loads a subagent when
both surfaces agree. Writing one without the other leaves Codex in a state
where a subagent file exists but is invisible, or the registry advertises a
subagent whose file is missing. A naive two-task playbook (write the file, then
update the registry) can fail between the two writes and leave exactly that
partial state behind.

`docs/adrs/adr-0002-collection-boundary.md` already records that these modules
are reusable, site-independent primitives. This ADR records the design
decisions behind their shape. They were identified as out of scope during
review of site PR 3 and are captured here so the rationale outlives the
original review thread.

## Decision

### Generic structured-config modules

Provide two narrow, single-purpose modules — `json_file` and `toml_file` — that
manage one nested value inside a structured document rather than treating the
file as text. Both share the same contract:

- `path` is the file to manage; `key` is a dot-separated path into the
  document, where a literal dot is escaped as `\.`; `value` is the desired
  value when `state=present`; `state=absent` removes the addressed key; `mode`
  optionally enforces file permissions.
- The module reads the existing document (treating an absent file as empty),
  parses it into a real data structure, sets or deletes only the addressed
  leaf, and writes the document back atomically only when the content actually
  changed. An unchanged document produces no write and reports `changed: false`.
- Intermediate tables or objects along the key path are created on demand for
  `state=present`. A path component that exists but is not a table or object is
  a hard error, so the module never silently overwrites a scalar with a table.

This keeps each task idempotent and side-effect-local: two tasks may manage two
different keys in one file without fighting over the rest of the document, and
operator edits to unrelated keys survive a playbook run. The modules carry no
knowledge of any specific tool; they are pure structured-file editors, which is
why they sit at the bottom of the collection's dependency graph and are reused
by the higher-level agent-configuration modules.

### Named-entry ownership in the site-local `mcp_cli` role

The site-local `mcp_cli` role applies the same joint-ownership principle to the
MCP CLI's JSON registry, but its ownership boundary is a named server entry
rather than an individual nested leaf. `mcp_cli_servers` supplies the names the
role manages. During convergence, the role preserves unrelated top-level keys
and server entries, while each supplied name is replaced wholesale. A
non-recursive merge is intentional: changing a server's transport must remove
superseded keys instead of leaving a stale `command` beside a new `url`.

The role does not prune entries omitted from an override and has no absent
state. This keeps an operator's existing entries safe when a site profile
selects a smaller managed set. An existing registry must be valid JSON with an
object root and, when present, an object-valued `mcpServers` key. The role
rejects malformed JSON, invalid registry shape, and a non-mapping managed
server set before writing. The registry directory and file are owner-private
(`0700` and `0600`), and optional verbosity-one diagnostics report only bounded
merge metadata when both Ansible verbosity is at least one and `mcp_cli_debug`
is explicitly enabled (it defaults to `false`); `-v` alone does not enable
them. Registry content is never included in those diagnostics. The role also
bounds the resource and privacy exposure of the read-modify-write path with
`mcp_cli_max_registry_bytes: 1048576` (1 MiB): it checks an existing file's
size before reading it and rejects larger files without decoding or parsing
them. An absent file remains eligible for normal initial seeding. The same
verbosity-one diagnostic exposes bounded transaction telemetry: fixed
`lock=acquired|contended` and `merge=updated|already-converged` outcomes,
`lock_retries`, `lock_wait_ms`, `read_merge_write_ms`, and `transaction_ms`.
Alongside that opt-in Ansible diagnostic, the helper emits path-free start and
finish spans beginning with `trace=mcp-cli span=registry-transaction` and using
fixed `operation`, `lifecycle`, `outcome`, `lock`, `retry_count`, and
`duration_ms` fields. These measurements contain no registry data, paths, URLs,
server definitions, or raw exception text.

The role is site-local because the registry path, managed server catalogue, and
provider ordering are part of this repository's host profile. The site playbook
runs it after `node_packages` and `rust_crates`, which provide the
`codegraph-mcp` and `mcp` executables referenced by the default entries. Its
Rocky 10 Molecule stack scenario supplies fake providers, exercises the
read-modify-write boundary, and verifies preserved values, exact replacement,
provider commands, and private permissions.

### Registry coordination in `codex_cli_subagent`

`codex_cli_subagent` treats the subagent file and its `config.toml` registry
entry as a single coordinated operation rather than two independent tasks. For
`state=present` it builds and validates the subagent TOML document, derives the
registry entry (including the `config_file` pointer back to the subagent file),
writes the subagent file, then writes the `[agents.<slug>]` registry entry. For
`state=absent` it removes the subagent file and deletes the registry entry. The
module's `changed` result is the disjunction of the two surfaces, so a run that
touches either surface reports a change.

The registry slug is derived from the on-disk file stem rather than from the
operator-supplied `name`. This keeps the file name, the registry key, and the
returned slug in lockstep even when an explicit `path=` is given whose basename
differs from `name`.

The Codex provisioning shape — registry coordination, two-file rollback, and
blank-string validation — is specific to Codex and deliberately does **not**
generalize to the Claude Code subagent counterpart. The Codex-only helpers
therefore live in `module_utils/codex_subagent_helpers.py`, which keeps the
module entry point under the project's 400-line cap while keeping the
Codex-specific contract in one place.

### Snapshot-restore rollback contract

Before either surface is written, the module captures a snapshot of both files
— their text content and permission bits, or a marker that the file was absent.
If the registry write fails after the subagent file has already changed on
disk, the module restores both snapshots so neither surface is left partially
updated. The rollback primitives live in `module_utils/file_rollback.py` and
are deliberately small and policy-free:

- `snapshot_path` records the current content and mode (or marks the file
  absent), resolving the path against the operator's home directory and
  following symlinks so the snapshot describes the file the writer will
  actually edit.
- `restore_snapshot` puts the captured state back: a previously absent file is
  removed, and captured content is written atomically with its recorded mode
  reapplied.

The module composes these into its own policy: rollback runs only when the
subagent file actually changed and only outside check mode, and the rollback is
logged so the operator sees both the original registry error and the recovery
action. A failure during rollback itself fails the module rather than masking
the original error. The contract is locked by unit tests that assert both files
return to their pre-operation state when a registry write fails.

### `tomlkit` over a standard TOML library

Every writer that edits an operator-owned TOML file goes through `tomlkit`, a
formatting-preserving TOML library, rather than the standard-library `tomllib`
(which is read-only) or a plain serialize-from-scratch writer. This covers
`toml_file` and the shared registry and config writers used by
`codex_cli_subagent`, `codex_cli_mcp`, `codex_cli_hook`, and the DeepSeek-TUI
hook module. The files they edit — chiefly `~/.codex/config.toml` — are
frequently hand-authored, so comments, key order, table layout, and whitespace
carry operator intent. A round-trip through a non-preserving writer would
reformat the entire file on the first managed change, producing a large, noisy
diff that obscures the one line that actually changed and discards operator
annotations. `tomlkit` mutates only the addressed node and otherwise leaves the
document untouched.

The preserving round-trip is anchored in two shared helpers. `load_toml_file`
parses with `tomlkit` and returns a document that callers mutate in place;
`write_toml_if_changed` renders that document back through `tomlkit` only when
the serialized text differs. Because the same document carries the file's
trivia from load to write, an edit to one key leaves the rest of the file
unchanged. Structured results returned to Ansible are passed through
`unwrap_toml` first, so the JSON-serialized module output never leaks `tomlkit`
wrapper types.

There is one deliberate exception to that preservation guarantee: a one-time
compatibility cleanup. Earlier revisions wrote sccache variables with
`blockinfile`; on a host that already had a top-level Codex `[env]` table, that
block produced invalid TOML the structured modules could not parse. `toml_file`
now owns those keys, so on load it strips the exact legacy managed block via
`strip_legacy_sccache_env_block`. Because `changed_value` is seeded from
whether that strip fired, a run that finds the legacy block rewrites the file —
and removes the block — even when the requested key operation is itself a
no-op, including a `state=absent` for a key that does not exist. The same
cleanup runs on the registry path, which writes back when either the entry
changed or the legacy block was stripped. This is intentional: the rewrite
repairs a file the modules would otherwise fail to parse, and it touches only
that one obsolete block, not operator-authored content elsewhere in the
document.

`tomlkit` is a target-host runtime dependency, installed as `python3-tomlkit`
on managed hosts, so the helpers import it lazily and fail with a clear,
actionable message when it is missing. In check mode they fall back to a minimal
`tomllib`-backed adapter, so a dry run can still make a parse-and-change
decision without requiring `tomlkit` to be installed first.

The deterministic `dump_toml` renderer is retained for one narrow purpose:
rendering content that is generated wholesale and has no operator formatting to
preserve. The clearest case is the per-subagent TOML file that
`codex_cli_subagent` writes in full; there, canonical, stable output is the
right choice. `write_toml_if_changed` therefore dispatches on the value it is
given — a `tomlkit` document is rendered preservingly, while a plain mapping is
rendered with `dump_toml` — so generated files stay deterministic without
forcing operator-owned files to lose their formatting.

One consequence is visible when the last managed entry is removed from an
otherwise empty file: `tomlkit` serializes an empty document as an empty file,
whereas the old deterministic writer emitted a lone newline. Both are valid,
and operator content in a non-empty file is untouched.

### Exception-handling boundary

A registry write reports failure the Ansible way, by calling `fail_json`. That
call normally ends the module immediately, which would skip rollback and leave
the partial state on disk. To keep rollback in the failure path,
`codex_cli_subagent` wraps the module in a `RegistryModuleProxy` whose
`fail_json` raises a typed `RegistryWriteError` instead of exiting.

The handlers then catch **only** `RegistryWriteError`. When it is raised, the
module runs the coordinated rollback and re-reports the failure through the real
`module.fail_json` with a message that names the subagent. Every other
exception propagates unchanged, because an unexpected error (for example a
`RuntimeError` from a programming fault or an unforeseen I/O condition) signals
a bug rather than an expected validation failure, and must not be swallowed by
the rollback path or masked as a tidy registry error. This boundary is locked
by unit tests that assert an expected registry failure triggers rollback and a
clean `fail_json`, while an injected `RuntimeError` propagates out of `main`
untouched on both the present and absent paths.

## Addendum — 2026-09-13

Logged 2026-09-13 to record the MCP CLI registry module migration while
preserving the accepted decision above as historical context. The registry
implementation moved from the role-private helper path to
`df12.agent_configs.mcp_cli_registry`. The top-level `mcp_cli` role now
delegates the transaction to that collection module; it retains site-local
wiring and provider policy rather than owning the implementation.

The module's check-mode contract does not acquire the registry lock and reports
`lock=not-attempted` in both its diagnostic and span telemetry. Expected
transaction failures remain bounded and diagnosable through categories such as
`[invalid-json]`, `[invalid-managed-server-set]`, and `[lock-timeout]`. Managed
server values are redacted at the module boundary, so diagnostics and failure
reporting do not expose registry contents.

## Consequences

- Playbooks edit structured agent configuration by addressing individual keys,
  so multiple tasks can manage one file and operator edits to unrelated keys
  survive. There is no marked-block or whole-file ownership to coordinate.
- The Codex subagent file and its registry entry are always consistent after a
  run: either both reflect the desired state, or — when the registry write
  fails — both are restored to their prior state. Operators never see a
  subagent that exists but is unregistered, or registered but missing.
- Every TOML config writer requires `tomlkit` on the target host for real
  changes, not just `toml_file`. This is an extra runtime dependency beyond the
  standard library, installed as `python3-tomlkit` on managed hosts and
  mitigated by a lazy import, a clear failure message, and a check-mode
  fallback.
- The formatting-preservation guarantee holds except for the one-time legacy
  sccache block cleanup. A run against a file that still contains that block
  reports `changed` and rewrites the file to drop it, even when the requested
  key operation is a no-op. This is a deliberate repair of otherwise unparsable
  TOML, not general reformatting, and it settles after the first run touches
  each affected file.
- The rollback primitives in `file_rollback.py` are reusable by any future
  module that must coordinate writes across more than one file. New callers
  supply their own rollback policy; the primitives stay opinion-free.
- The exception boundary depends on the `RegistryModuleProxy` indirection.
  Contributors changing the Codex failure path must preserve the invariant that
  only the registry failure is caught and that all other exceptions propagate,
  or the rollback guarantee and the bug-surfacing guarantee both weaken.
- The Codex-specific helpers stay out of the shared subagent utilities. A future
  tool with the same registry-plus-file shape should reuse `file_rollback.py`
  and the coordination pattern described here rather than forcing the
  Codex-only helpers to generalize.
- These modules assume Ansible's per-host execution model, where tasks within a
  play run sequentially against a host. The read-modify-write round-trip and
  the snapshot-restore rollback are not safe against a second process mutating
  the same file concurrently, and no file locking is provided. A playbook must
  not run two tasks that write the same config file in parallel (for example via
  `async`/`poll: 0`); the supported pattern is one writer at a time per file.

## Addendum — 2026-10-10

The Codex subagent implementation now separates document construction in
`codex_subagent_definition` from coordinated module operations in `codex_ops`.
The latter retains the registry transaction and rollback path. The existing
`codex_subagent_helpers` import path remains a compatibility facade that
re-exports the established helpers. This extraction preserves the module's
options, results, paths, and runtime behaviour; it does not change the accepted
transaction or failure-handling contract above.

## Addendum — 2026-11-02

The rollback primitives no longer depend on the Ansible module boundary. They
moved to `module_utils/file_backup.py`, with `module_utils/file_rollback.py`
retained as a compatibility facade that re-exports the same names. Both
`snapshot_path` and `restore_snapshot` now return explicit success/error tuples
instead of calling `fail_json()`: `snapshot_path` returns
`(FileSnapshot, None)` or `(None, error_message)`, and `restore_snapshot`
returns `(True, None)` or `(False, error_message)`.

The Ansible boundary moved to `module_utils/codex_registry.py`, which converts
those tuples into `fail_json()` calls. It attempts both restores before
failing, so a failure in the first does not leave the second surface partially
updated, and it reports the original registry error alongside any restore
diagnostic. The accepted transaction and failure-handling contract above is
unchanged; only the layer that owns `fail_json()` moved. Direct importers of
the helpers must inspect the returned tuple, as recorded in
`docs/migration-0.2.0-file-rollback-helpers.md`.

## Addendum — 2026-11-11

The concurrency consequence above is superseded for the lock-aware JSON and
TOML paths. Those paths now serialize cooperative same-host processes with an
exclusive `flock` on a stable sibling `.lock` file, including across atomic
replacement writes, implemented by `module_utils/config_lock.py` and its
module-boundary adapter `module_utils/config_module_lock.py`. The original
consequence is retained above as the accepted decision at the time; the
contract below describes the current behaviour.

- `config_lock.file_lock()` owns the sibling `<name>.lock` file and holds an
  exclusive `fcntl.flock()` for the whole read-modify-write transaction. The
  lock lives on a sibling rather than on the configuration descriptor because
  `os.replace()` swaps the inode: a lock held on the original descriptor would
  not exclude a writer that opened the replacement. The sibling file keeps its
  identity across the replacement, so the lock remains stable.
- `config_module_lock.module_file_lock()` derives check mode from the module,
  translates `FileLockError` through `fail_with_io_error`, and records bounded
  `file_lock` start and finish events. The finish event always carries
  `outcome`; it carries `wait_ms` and `total_ms` only when a `LockReport`
  exists, so a failure that happens before the lock is opened or acquired omits
  both durations. Outcomes are limited to `acquired`, `contended`, `unlocked`,
  `open-failed`, `acquire-failed`, `release-failed`, and `aborted`. Paths and
  raw error text stay out of the event so its fields remain bounded; the
  structured `file_lock_failed` log still carries the error. `file_lock()`
  yields the same values as a `LockReport` for callers outside the module
  boundary.
- The wrapper owns entering the lock and translating its failures; the
  `LockTelemetry` observer owns the event schema above. The wrapper's clock,
  correlation-id source and observer arrive together in a `LockRuntime` whose
  defaults are the production implementations. Grouping them keeps the wrapper
  a three parameter function under the `max-args` limit, and it gives tests one
  seam to replace rather than three independent monkeypatches.
- Acquisition waits indefinitely for a cooperative same-host holder. Check
  mode opens an existing lock read-only and never creates lock state. A
  present-state operation creates the parent and lock before it knows whether
  the document will change.
- An absent-state transaction whose parent directory is missing cannot have a
  file to change, so it reports no change before reading or writing.
  `config_module_lock.parent_missing_for_absent()` makes that decision at each
  entry point, called through
  `config_module_lock.absent_state_skips_transaction()`. The predicate is named
  for the filesystem read it performs, not for a test over known data, and it
  propagates `OSError` rather than answering "no parent" when the read fails.
  It stats the parent rather than asking `Path.exists()`, which reports a
  symbolic-link loop as a missing path, so only `FileNotFoundError` and
  `NotADirectoryError` prove absence. The module-boundary wrapper reports that
  error through `fail_with_io_error`, so a parent the module cannot inspect
  fails the run with the path and the underlying error instead of being
  mistaken for an absent configuration. Deciding before the lock is taken
  closes the window in which a cooperative writer could create the parent
  between the check and the read, leaving the absent-state transaction to write
  without the lock. The alternative, entering the lock and creating the parent,
  would leave a directory and lock file behind for a transaction that never
  writes.
- The rule above does not cover every absent-state transaction. One that can
  still publish paired files or explicit global hook options may write despite
  the absent state, so it creates the parent directory and lock as a
  present-state transaction does. Operators must not read "absent" as a promise
  that such a task leaves the filesystem untouched.
- Advisory locking does not protect NFS-backed files or writers that ignore
  the lock, and playbooks must not run parallel tasks that bypass it. The lock
  is keyed on the requested path, which `expand_path()` normalizes lexically
  rather than resolving symbolic links, so a symlink and its target do not
  share a lock. Publication also replaces the symlink rather than updating its
  target. Both predate the lock; using one resolved configuration identity is
  tracked in issue #385.
- `mcp_cli_registry` keeps its separate bounded-retry policy on a
  caller-supplied private lock path so it can report a `lock-timeout`
  diagnostic; it does not use the shared indefinite-wait lock.

The [0.2.0 migration notes](../migration-0.2.0-config-advisory-locking.md)
describe the operator-visible consequences.

## Addendum — 2026-11-14

Two contracts around the shared lock are now explicit rather than conventional.

A multi-file transaction that already holds the lock writes its TOML half
through `manage_named_toml_entry_locked`, a public entry point separate from
`manage_named_toml_entry`, which acquires the lock itself. The split states the
caller-held case in the API rather than in a convention, so a caller that
already holds the lock cannot reacquire it and deadlock, and no public
signature carries a parameter that only one of its paths reads.

Lock transactions are observable as one `configuration-lock` span identified by
a correlation id. A `file_lock` start event opens the span; a `wait-started`
event records the moment a contended acquisition begins blocking, before the
wait ends; a `span` event records the bounded outcome with `duration_ms` and,
when a report exists, `wait_ms` and `total_ms`; and a finish event closes the
span with the same outcome and a one-unit increment of the matching
`lock_<outcome>` counter. The counters use the closed outcome set above, and
the path and raw error text remain in the structured `file_lock_failed` log, so
every field stays bounded. These signals satisfy the observability follow-up
previously deferred to issue #412.

The selected sink is the Ansible module's own structured log, written through
`log_operation`. A module is a short-lived process started per task, so it has
no long-lived metrics endpoint to export to, and its output is already
collected by the operator's existing log pipeline. Emitting a fixed label
vocabulary and bounded durations as log events lets any log-based aggregator
derive the counters and latency without the collection owning a client,
configuration or push gateway. A future external backend would consume the same
events rather than change this contract.

## Addendum — 2026-12-06

Three failure-path results are now explicit.

A structured-file publication (`json_file`, `toml_file`) builds its result
while it holds the lock but calls `exit_json()` only after the lock context
exits. `exit_json()` raises `SystemExit`, which the lock treats as a
transaction ending normally; reporting inside the lock therefore suppressed a
release or close failure and let a run claim success under a lock it had not
released. Building the result inside the lock keeps the publication and the
reported change together, while reporting after release makes a release failure
fail the module through `fail_with_io_error`. A genuine transaction-body error
still takes precedence over a release failure.

A contended acquisition whose wait observer raises now closes the lock
descriptor before propagating. The exclusive lock was never taken, so the
failure is reported as an acquisition failure and no descriptor leaks.

`manage_named_json_entry_with_prior()` returns the prior-existence fact from
the document read under the lock, and `deepseek_tui_mcp` derives its
`state_transition` from that fact rather than from a read taken before the
lock. A cooperative writer that ran between the pre-lock read and acquisition
could otherwise make an absent-state run report `unchanged` while it removed
the entry. The sibling lock still serializes the publication itself; this
change fixes the reported result.

## Addendum — 2026-12-17

The preservation guarantee has a second deliberate exception. The decision and
consequence above name only the one-time legacy sccache block cleanup; both are
retained as the accepted text at the time, and this addendum supersedes the
word "one" in them.

The `sccache_user` role now removes the whole top-level `env` key from
`~/.codex/config.toml`, including entries an operator or another tool added. It
does so with an ordinary `toml_file` task and `state: absent`, so the module
keeps its contract: it removes the key it was given and leaves the rest of the
document unchanged. The exception is the role's. It names a table that may hold
entries the role did not write.

Removing only the role's own keys was rejected. Codex ignores the top-level
`env` key and warns about it in every session, so any entry left there would
keep the warning and still have no effect. The role writes its own values to
`shell_environment_policy.set`, which Codex passes to tool shells.

Unlike the legacy block cleanup, this is not a one-time repair. Every run
removes the key if something has written it again, and reports `changed` only
then.

The [migration note](../migration-0.2.0-codex-sccache-environment.md) tells
operators how to list existing entries and move those still wanted before the
first run.

## Addendum — 2026-12-31

`df12.agent_configs.codex_cli_env` is now the collection's writer of Codex's
environment variables. It replaces the `toml_file` tasks that the previous
addendum describes: one module writes `shell_environment_policy.set`, stores
every value as text and removes the top-level `env` key, so a role cannot write
the variables and forget the clean-up. It loads and renders the document with
the helpers above, so the preservation guarantee and its exceptions are
unchanged.

The compile-admission hand-over (`df12.buildlimits.compiler_wrappers`) keeps
its own writes to `shell_environment_policy.set`. It records the value each key
had before the takeover and restores it on give-back, which a declarative
writer cannot do, and it edits Cargo and Claude settings in the same
transaction. The ownership rule is one writer per key: a site that hands
`RUSTC_WRAPPER` to the hand-over sets
`sccache_user_manages_rustc_wrapper: false`, and the other keys of the two
writers do not overlap. A give-back never writes an earlier value to the
top-level `env` table: it removes the managed value and drops the record. An
empty table can be left behind, which the next `sccache_user` run removes.
