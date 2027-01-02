# Migrating to 0.2.0: scratch sweep and uv cache prune

## What changed

The `rust_cleanup` role can install two further user timers,
`stale-scratch-sweep` and `uv-cache-prune`. Both are off by default, so a host
that sets nothing gains no timer and deletes nothing.

## Who needs to act

- A host with hand-installed units of these names keeps them while the switches
  are off. Switching one on replaces them.
- The sweep is refused for root, and the prune for a uv older than 0.9.4.

See [Sweeping scratch directories](users-guide.md#sweeping-scratch-directories)
before enabling either.
