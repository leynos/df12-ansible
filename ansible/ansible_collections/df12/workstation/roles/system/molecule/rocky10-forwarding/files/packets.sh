#!/bin/sh
# Two network namespaces on either side of this guest, and packets between them.
# usage: packets.sh topology | send 4|6
set -eu

# `ip -n` and `ip netns exec` also mount a new /sys, which a rootless container
# may not do, so every command on the far side enters the namespace this way.
inside() {
  namespace=$1
  shift
  nsenter --net="/run/netns/$namespace" -- "$@"
}

case "$1" in
  topology)
    for side in 1 2; do
      ip netns delete "side$side" 2>/dev/null || true
      ip link delete "to$side" 2>/dev/null || true
      ip netns add "side$side"
      ip link add "to$side" type veth peer name uplink netns "side$side"
      ip address add "10.77.$side.1/24" dev "to$side"
      ip address add "fd00:77:$side::1/64" dev "to$side" nodad
      ip link set "to$side" up
      inside "side$side" ip link set lo up
      inside "side$side" ip address add "10.77.$side.2/24" dev uplink
      inside "side$side" ip address add "fd00:77:$side::2/64" dev uplink nodad
      inside "side$side" ip link set uplink up
      inside "side$side" ip route add default via "10.77.$side.1"
      inside "side$side" ip -6 route add default via "fd00:77:$side::1"
    done
    # The first packet must not be lost to neighbour discovery.
    for side in 1 2; do
      inside "side$side" ping -c 1 -W 5 "10.77.$side.1" >/dev/null
      inside "side$side" ping -c 1 -W 5 "fd00:77:$side::1" >/dev/null
    done
    ;;
  send)
    # Succeeds only if a packet from side 1 is forwarded to side 2 and back.
    if [ "$2" = 4 ]; then address=10.77.2.2; else address=fd00:77:2::2; fi
    inside side1 ping -c 2 -W 2 "$address" >/dev/null
    ;;
  *)
    echo "unknown action: $1" >&2
    exit 64
    ;;
esac
