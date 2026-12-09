#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=server/common.sh
source "$(dirname -- "$0")/common.sh"
[[ $# == 1 && $1 == --remove-service ]] || { echo 'Usage: sudo bash server/uninstall.sh --remove-service' >&2; exit 2; }
require_server
[[ -e $lib/installed ]] || exit 0
exec 9>"$base/lock"
flock -x 9
if [[ -L $base/current ]]; then
    /usr/local/sbin/felixproxy backup --lock-held
fi
systemctl disable --now felixproxy.service
rm -f -- "$unit" "$journal" "$sysctl_conf" /usr/local/sbin/felixproxy "$lib/installed" "$lib/hysteria"
systemctl daemon-reload
echo 'Service removed. Private state, ACME files and backups are retained.'
