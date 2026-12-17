# Migrating to 0.2.0: build-limits priority admission

## What changed

The admission role gains two opt-in settings that control queue order in the
build-limits supervisor. By default admission stays first-in, first-out.

| Setting                         | Default | Meaning                                                                   |
| ------------------------------- | ------- | ------------------------------------------------------------------------- |
| `admission_priority`            | `off`   | `off` keeps first-in, first-out; `gating` prefers gating compiles         |
| `admission_priority_max_bypass` | `4`     | Times one request may be overtaken before it is protected, from 1 to 1000 |

A gating compile builds a procedural macro or a build script, which other
crates must wait for. With `gating`, such a compile may overtake queued work.
The bound stops ordinary work from waiting indefinitely: a request overtaken
that many times is protected from further overtaking.

While `admission_priority` is `off`, the role renders neither key, so the
supervisor configuration is byte-identical to the one an earlier release wrote
and a package pin that predates the keys keeps reading it. The role refuses an
unknown switch value, and a bound that is not a whole number from 1 to 1000,
before it writes the file.

## Who is affected

- Hosts that keep the default (`off`) need no action. Their configuration does
  not change.
- Hosts that set `admission_priority: gating` need a package pin that includes
  leynos/buildlimits#121. A supervisor from an older pin does not recognize the
  keys and refuses to start with status 2.

## Operator actions

Enable the policy in this order, because a package that predates the keys
cannot read them:

1. Merge the package change in leynos/buildlimits.
2. Bump `admission_package_rev` to a commit that includes it, and provision with
   `admission_priority` still `off`.
3. At a quiet point, set `admission_priority: gating` on one host, optionally
   with `admission_priority_max_bypass`, provision again, and confirm that the
   supervisor restarts and reports ready.

To go back, set `admission_priority: off` and provision again. The next
configuration omits both keys.

## Further reading

- [Users' guide](users-guide.md), section "Priority admission".
- [Developers' guide](developers-guide.md), section "Priority admission
  settings".
- [Admission role README](../ansible/ansible_collections/df12/buildlimits/roles/admission/README.md).
