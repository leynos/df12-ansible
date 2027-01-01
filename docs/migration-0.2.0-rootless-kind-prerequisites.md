# Migrating to 0.2.0: Rootless kind prerequisites and IPv4 forwarding

## What changed

The `df12.workstation.system` role gains two opt-in switches, both off by
default, so an upgrade changes no host by itself:

- `system_rootless_kind_prerequisites` loads the packet-filter modules that
  rootless kind needs, now and at every boot.
- `system_ipv4_forwarding` turns on `net.ipv4.ip_forward`, behind a
  `df12-forward-guard.service` that drops every forwarded packet. IPv6
  forwarding is never changed.

## Who is affected

Only operators who set one of the switches. Before enabling forwarding, note
that:

- a forwarding host routes packets on any interface, and the guard is what stops
  them;
- the guard's table is in the `inet` family, so it also stops a host that
  already routes IPv6;
- a flushed or altered table is normally repaired at the watcher's next check,
  about one second plus the time the check takes, and packets can pass until
  then. If `nft` stalls, the window is about six seconds and forwarding is then
  turned off; if `nft` fails, forwarding is turned off and the table returns
  only when `nft` works again. systemd stops retrying after five failed starts
  in five minutes, leaving forwarding off;
- a host that must route sets `system_ipv4_forwarding_guard: false` and supplies
  its own forward-hook policy.

## Operator actions

A run with `system_ipv4_forwarding_apply: false` writes the guard files without
applying them; the next run that applies restarts the unit, even though it
finds the files unchanged.

Set the switch wanted and run the role. To roll back, set it to `false` and run
the role again. The users' guide describes
[the kind modules](users-guide.md#rootless-kind-prerequisites) and
[forwarding and its guard](users-guide.md#ipv4-forwarding), including the
checks to run on the host.
