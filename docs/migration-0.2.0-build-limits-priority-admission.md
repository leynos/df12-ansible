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
before it writes the file. It checks the bound while the policy is `off` as
well. A bound given as text may have at most 19 digits, leading zeros included.

## Who is affected

- Hosts that keep the default (`off`) need no action. Their configuration does
  not change, and the role's new default package pin restarts the supervisor
  once. That package also raises each admitted compile's `oom_score_adj` to 800
  (leynos/buildlimits#118), so that under memory pressure the kernel prefers a
  compile to the supervisor and the cache server.
- Hosts that set `admission_priority: gating` need a package pin that includes
  leynos/buildlimits#121. A supervisor from an older pin does not recognize the
  keys and refuses to start with status 2.

## Operator actions

Enable the policy in this order, because a package that predates the keys
cannot read them:

1. Check which buildlimits release the host runs. If it predates the graceful
   supervisor restart (leynos/buildlimits#14), the package upgrade in the next
   step refuses queued builds and terminates running ones. Pause builds first,
   as the [standalone migration note][before-upgrade] describes.
2. Provision with `admission_priority` still `off`, so that the host runs a
   package that knows the keys. The role's default `admission_package_rev`
   includes the change; a site that overrides the pin must first move it to a
   commit that includes leynos/buildlimits#121.
3. At a quiet point, set `admission_priority: gating` on one host, optionally
   with `admission_priority_max_bypass`, provision again, and confirm that the
   supervisor restarts and reports ready.

To go back, set `admission_priority: off` and provision again. The next
configuration omits both keys.

## Further reading

- [Users' guide](users-guide.md), section "Priority admission".
- [Developers' guide](developers-guide.md), section "Priority admission
  settings".
- [Admission role README][admission-readme].

[before-upgrade]: migration-standalone-buildlimits.md#before-you-apply-it
[admission-readme]: ../ansible/ansible_collections/df12/buildlimits/roles/admission/README.md
