#!/bin/sh
# Wait until the guard script itself finds its whole table again and forwarding
# is back on, and print how long that took. The script's own check is polled, so
# a slow nft call delays the answer and is not mistaken for a missing table.
# The watcher's forwarding-off interval is too short to observe without a race;
# the scripted tests hold it.
# usage: restored.sh SECONDS
set -eu

start=$(date +%s%3N)
until /usr/bin/python3 /usr/local/libexec/df12-forward-guard/forward_guard.py check \
  --nft /usr/sbin/nft --rules /etc/df12-forward-guard.nft 2>/dev/null &&
  [ "$(cat /proc/sys/net/ipv4/ip_forward)" = 1 ]; do
  if [ $(($(date +%s%3N) - start)) -ge $(($1 * 1000)) ]; then
    echo "the guard was not restored within $1 s" >&2
    exit 1
  fi
  sleep 0.2
done

# A check that succeeds too late is still a failure.
elapsed=$(($(date +%s%3N) - start))
if [ "$elapsed" -gt $(($1 * 1000)) ]; then
  echo "the guard passed its check only after $elapsed ms, over the $1 s limit" >&2
  exit 1
fi
echo "the guard passed its check $elapsed ms after the wait began"
