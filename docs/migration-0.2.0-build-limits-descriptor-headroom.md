# Migrating to 0.2.0: build-limits descriptor headroom

## What changed

The build-limits supervisor now requests an explicit soft and hard open-file
limit. The default is `524288:524288`, which raises the supervisor's inherited
soft limit while retaining the observed hard limit available to existing
compiler callers. The admission role validates the configured integer
(`admission_nofile_limit`, minimum `4096`) against the running user manager's
hard limit and the kernel's `/proc/sys/fs/nr_open` ceiling. Provisioning does
not raise either ceiling.

The site exposes the default through `build_limits_nofile_limit`; its per-user
role wiring passes this as `build_limits_user_nofile_limit` to the admission
role. A direct admission-role configuration uses `admission_nofile_limit`.
Choose a value the user manager and kernel can grant. Because the supervisor's
hard limit must accommodate caller soft limits, callers with a soft limit above
the selected value cannot be admitted with that setting.

## Who is affected

- Hosts that use build-limits receive the explicit `524288` supervisor limit
  on their next provisioning run, unless they override it.
- Hosts that set a lower limit must keep it at or above `4096` and within both
  the user manager's hard limit and `fs.nr_open`.
- Hosts whose compiler callers have a soft open-file limit above a configured
  supervisor hard limit must raise that setting to accommodate those callers.
- The managed sccache service keeps its inherited limits. Assess its effective
  limits and resource needs separately; this change does not set them.

## Operator actions

### Select and provision a limit

The default retains the observed `524288` user-manager hard limit and raises
the supervisor soft limit from its inherited `1024`. For a host with lower
ceilings, set a supported value of at least `4096` that fits both ceilings and
existing caller soft limits. Set the site value in
`ansible/group_vars/all/main.yml`:

```yaml
build_limits_nofile_limit: 131072
```

The site maps this value to `build_limits_user_nofile_limit`; direct role users
can set `admission_nofile_limit`. If the preflight rejects the value, use the
reported user-manager or kernel ceiling to select a lower value. The role does
not change the user manager, host-wide limits, or kernel settings.

### Deploy at a quiet point

Prevent new builds and coordinate a quiet maintenance point. Use
`build-limits-status` to confirm that no requests are waiting, no compiler
groups are running, and no tokens are held. In cached mode, also account for
detached sccache work: zero visible compiler roots do not establish that a live
server is idle. Stop the managed cache and leave it stopped while the
supervisor verifies that it is stopped and its reported control group is empty.
Then stop the supervisor before applying changed package, configuration or unit
files. With `admission_activate: true`, the role refuses restart-required
changes while either service is active or unverified; it does not interrupt
compiler groups. If `admission_activate: false` deferred activation, apply the
unit at the same quiet point, after both services are stopped:

```bash
systemctl --user daemon-reload
systemctl --user start buildlimits-supervisor.service
```

In cached mode the notifying supervisor checks for previous cache work before
opening its pool and listener. Systemd starts sccache only after the supervisor
sends `READY=1`. Do not restart a live cache to clear a drain; leave it stopped
until its work is accounted for. `TimeoutStopSec=infinity` keeps systemd from
forcing the supervisor down while cached work remains unaccounted.

### Verify the applied host change

Repository tests and Molecule validate the proposed role behaviour. They do not
establish that a host has received the setting. After provisioning, check the
running service and its process limits:

```bash
build-limits-status
systemctl --user show buildlimits-supervisor.service \
  --property=MainPID,LimitNOFILE,LimitNOFILESoft
cat /proc/$(systemctl --user show buildlimits-supervisor.service \
  --property=MainPID --value)/limits
```

The supervisor's `Max open files` soft and hard values should both equal the
configured value. The status reports the supervisor's current descriptor count
and effective limit. Inspect `buildlimits-sccache.service` and its process
limits separately when assessing the cache server. An applied host setting is
distinct from a successful rerun of gates that previously failed; record those
outcomes separately.

### Recover from a refused or unsuccessful change

If preflight refuses the requested value, restore the previous configuration or
choose a value of at least `4096` that fits the reported ceilings and existing
caller soft limits, then provision again. If a changed unit has already been
written, coordinate another quiet period, verify stopped-and-empty cache state,
stop both services, reload the units and start the supervisor through its
readiness barrier. A supervisor that cannot account for a previous cache exits
with status 2 before its status socket opens; inspect the user-unit status and
journal, restore manager connectivity if needed, stop the owned cache at a
quiet point, leave it stopped until accounting succeeds, then explicitly start
the supervisor. A live PID or zero visible compiler roots alone does not prove
the cache idle. Never bypass compile admission or change `lody-daemon.service`
as a recovery step.

## Capacity limits

The larger limit provides descriptor headroom for concurrent launches; it does
not replace the safe descriptor lifecycle and bounded queued-request handling
implemented for site issue 255. A higher limit alone is not proof of correct
descriptor ownership or bounded retention.

## Further reading

- [Users' guide](users-guide.md), section "Concurrent build limits".
- [Admission role README](../ansible/ansible_collections/df12/buildlimits/roles/admission/README.md).
- site issue 254 and
  companion site issue 255.
