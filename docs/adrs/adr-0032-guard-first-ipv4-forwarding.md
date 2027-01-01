# ADR 0032: Turn on IPv4 forwarding only behind a verified drop guard

## Status

Accepted on 2027-01-01.

## Context

Some software insists on `net.ipv4.ip_forward=1` on the host. A forwarding host
routes packets that arrive for addresses it does not own, on any interface, and
the role cannot rely on another firewall to stop them. Whatever enables
forwarding must therefore never do so without something that drops the
forwarded packets, at boot as much as during a run.

## Decision

A unit the role owns, `df12-forward-guard.service`, is the only thing that sets
the value. It sets forwarding to `0`, loads an nftables table of the role's own
whose forward chain drops everything, compares the whole table with a listing
held in its script, and only then sets `1`. It repeats the comparison one
second after the last one ended, and on any difference turns forwarding off
before it repairs. The role writes no `sysctl.d` file.

A changed script, rules file or unit takes effect only at a restart, which the
writing run may not make: apply can be off, or the run can fail part way. The
role therefore writes a marker, `restart-pending` beside the script, before it
replaces any of them, and removes it only after a restart and a verification
have succeeded. What this run changed is not enough to decide on a restart, and
the kernel listing cannot show that an old script is still running.

The comparison covers the whole table because the hook and drop policy can both
be listed while packets pass: an added `accept` rule, or a `dormant` flag on
the table.

## Alternatives considered

- A `sysctl.d` drop-in, with the guard loaded by a separate unit.
  `systemd-sysctl` applies the drop-in whether or not the guard loads, so a
  failed or masked guard leaves a forwarding host unprotected.
- A persistent ruleset in the distribution's `nftables.service`. It couples the
  guard to a file other software and operators rewrite, and nothing ties the
  sysctl to its presence.
- Setting the value from the role with `ansible.posix.sysctl`. It holds only at
  the time of the run: a flush or a reboot afterwards is not noticed.

## Consequences

- Accepted: after a flush or an outside change, packets can pass until the next
  check, about one second plus the time the check takes, and about six seconds
  if `nft` stalls.
- Accepted: a `sysctl.d` file that enables forwarding takes effect before the
  unit starts. The unit is ordered before `network-pre.target`, so links that
  NetworkManager or systemd-networkd bring up do not exist yet, and it sets `0`
  first. The ordering does not cover a link the initramfs configured, or a unit
  that cannot run at all.
- The guard drops forwarded IPv6 packets too, because its table is in the `inet`
  family.
- The expected listing in `forward_guard.py` and the rules template must change
  together, and a test holds them equal. A mismatch leaves forwarding off. The
  script does not read the rules file when it compares, so a rules file changed
  on its own is not noticed until it is next loaded.
- Declining the guard with `system_ipv4_forwarding_apply: false` rewrites the
  unit file at once, so the next boot of an enabled unit forwards with no
  table, while the running system keeps its table until then.
- A host that routes must decline the guard and supply its own policy.
