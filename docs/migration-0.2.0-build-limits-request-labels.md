# Migrating to 0.2.0: build-limits per-request cache labels

## What changed

The `admission` role's default `buildlimits` pin moves from `814a6c0` to
`0c5490a`. No role variable, `supervisor.toml` key, unit file or runtime
dependency changes, and `admission_priority` stays `off` by default.

## Who is affected

### Every host

- For each compile that is not an exempt toolchain query, `build-limits-rustc`
  now checks whether the compiler is a rustup proxy. When it is, the adapter
  runs `rustc --print sysroot` before it asks for admission. The package
  measured about 31 ms for that call. This happens whether or not outcomes are
  recorded, so build timings taken before and after the upgrade are not
  directly comparable. Queue order, capacity and admission rules are unchanged.
- The compiler adapters close the descriptors that `RUST_CLEANUP_LEASE_FDS`
  names before they start anything, and remove the variable
  (leynos/buildlimits#131). Without this, an sccache server started by a build
  could keep a build-tree lease for as long as it runs. Provision this pin
  before turning on `rust_cleanup_lease_cargo` on the same host.

### Hosts that record cache outcomes in sccache mode

- Each cached request is labelled from its own evidence, not from a counter
  window (leynos/buildlimits#108). The supervisor writes a small shell shim per
  concrete `rustc` under `$XDG_RUNTIME_DIR/buildlimits/shims` and one marker
  file per running group under `$XDG_RUNTIME_DIR/buildlimits/markers`, and
  sccache runs the shim in place of the compiler. Both directories are private
  to the owner. The runtime directory must allow programs to run from it.
- The history format moves from version 5 to version 6. Version 5 and older
  history stays readable. At the first restart with recording on, the
  supervisor seals or rewrites the active file before it adds a version 6 row.
- A row may carry the attribution `request`, and the reasons `shim_unreported`
  and `exit_unknown`. A query or dashboard that counts only `solo` and
  `unanimous` as attributed must add `request`.
- `build-limits-status` reports `N labelled of M outcomes` and the requests
  that fell back to the counter window. The metrics report gains `labelled` and
  `label_rate`.

## Operator actions

A host that does not record outcomes needs no action beyond provisioning, which
installs the pin and restarts the supervisor gracefully.

A host that records outcomes upgrades in the same two passes as before: first
with recording and the archive timer off, then with them on again at a quiet
point. The [users' guide](users-guide.md) gives the commands. The journal
readers ship in the same package, so the first pass upgrades them before
anything writes version 6.

## Going back

Set `admission_package_rev` to `814a6c0b3d0dc3b3630537078680a2f854cf7a96` and
provision again. The older package cannot read version 6 history: it reports a
version mismatch. On a host that has recorded with this pin, keep
`admission_cache_outcomes` off after the downgrade, or stop the supervisor and
move `cache-outcomes.jsonl` and the sealed and archived history out of
`~/.local/state/buildlimits` before recording again. Keep `cache-outcomes.salt`
with the history it belongs to.

## Further reading

- [Developers' guide](developers-guide.md), section "Provisioning collection".
- The package's
  [users' guide](https://github.com/leynos/buildlimits/blob/0c5490aaccd5507548def0f8d5f2af1ca21f8435/docs/users-guide.md),
  sections "Per-request cache labels on busy hosts" and "Build-tree leases".
