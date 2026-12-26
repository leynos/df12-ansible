#!/bin/sh
# Stands in for rustup in the Cargo lease tests. As rustup does, one file is
# both rustup and, invoked as `cargo`, its Cargo proxy, and it puts the proxy
# back over whatever stands beside it: always on `self update`, and after a
# toolchain install or update unless the automatic self-update is off
# (rustup 1.29, src/cli/self_update.rs).
set -eu

case ${0##*/} in
    cargo)
        printf 'proxy-cargo args=%s fds=%s\n' "$*" "${RUST_CLEANUP_LEASE_FDS:-none}"
        exit 0
        ;;
esac

settings=${RUSTUP_HOME:-$HOME/.rustup}/settings.toml

self_update_mode() {
    mode=$(sed -n 's/^auto_self_update = "\(.*\)"$/\1/p' "$settings" 2>/dev/null || true)
    printf '%s' "${mode:-enable}"
}

# By a staged link and rename, so the stand-in itself never leaves a gap.
relink_proxy() {
    staged=${0%/*}/cargo.rustup.$$
    ln -s -- "${0##*/}" "$staged"
    mv -f -T -- "$staged" "${0%/*}/cargo"
}

after_toolchain_change() {
    case $* in
        *--no-self-update*) return 0 ;;
    esac
    # Rustup asks whether `CI` is set, so an empty value counts.
    if [ -z "${CI+set}" ] && [ "$(self_update_mode)" = enable ]; then
        relink_proxy
    fi
}

case "${1:-} ${2:-}" in
    'set auto-self-update')
        case ${3:-} in
            enable | disable | check-only) ;;
            *) exit 1 ;;
        esac
        mkdir -p -- "${settings%/*}"
        others=$(grep -v '^auto_self_update = ' "$settings" 2>/dev/null || true)
        printf 'auto_self_update = "%s"\n%s\n' "$3" "$others" >"$settings"
        ;;
    'self update') relink_proxy ;;
    'toolchain install' | 'update '*) after_toolchain_change "$@" ;;
    *) echo rustup ;;
esac
