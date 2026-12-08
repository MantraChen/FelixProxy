#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=server/common.sh
source "$(dirname -- "$0")/common.sh"
[[ $# == 1 && $1 == --prepare ]] || { echo 'Usage: sudo bash server/install.sh --prepare' >&2; exit 2; }
require_server

for dep in curl openssl /usr/bin/python3 ss flock systemd-analyze; do
    command -v "$dep" >/dev/null || { echo "Missing dependency: $dep" >&2; exit 1; }
done
/usr/bin/python3 -c 'import yaml'
for file in felixproxy.service journald.conf config.yaml.template hysteria.release manage.py identity.py probe.py ../scripts/accounts.py ../client/mihomo-template.yaml; do
    [[ -s $server_dir/$file ]] || { echo "Missing project file: $file" >&2; exit 1; }
done
[[ -d $base ]] || mkdir -m 0700 -- "$base"
[[ ! -L $base && $(stat -c '%u:%g:%a' -- "$base") == 0:0:700 ]] || {
    echo 'Unexpected FelixProxy state directory owner, type or mode.' >&2; exit 1;
}
# The service account must traverse this directory to execute the binary.
install -d -m 0755 "$lib"
exec 9>"$base/lock"
flock -x 9
if [[ -e $lib/installed ]]; then
    PYTHONPATH="$server_dir/../scripts" /usr/bin/python3 "$server_dir/identity.py" verify
    echo 'Already prepared. Use deploy.sh for initial deployment or update.sh for the pinned binary.'
    if [[ -L $base/current ]]; then
        /usr/bin/python3 "$lib/manage.py" healthcheck --lock-held
    fi
    exit 0
fi
[[ ! -e $unit && ! -e $journal && ! -e $lib/hysteria && ! -e /usr/local/sbin/felixproxy ]] || {
    echo 'Existing installation files found. Inspect the partial or foreign installation before continuing.' >&2; exit 1;
}
check_ports
download=$(mktemp)
trap 'rm -f -- "$download"' EXIT
fetch_hysteria "$server_dir/hysteria.release" "$download"
PYTHONPATH="$server_dir/../scripts" /usr/bin/python3 "$server_dir/identity.py" provision
install -m 0755 "$download" "$lib/hysteria"
install -m 0644 "$server_dir/probe.py" "$lib/probe.py"
install -m 0600 "$server_dir/manage.py" "$server_dir/identity.py" "$server_dir/../scripts/accounts.py" \
    "$server_dir/config.yaml.template" "$server_dir/hysteria.release" "$server_dir/../client/mihomo-template.yaml" "$lib/"
printf '#!/bin/sh\nexec /usr/bin/python3 /usr/local/lib/felixproxy/manage.py "$@"\n' >"$lib/cli"
install -m 0755 "$lib/cli" /usr/local/sbin/felixproxy
install -d -m 0755 "$(dirname -- "$journal")"
install -m 0644 "$server_dir/journald.conf" "$journal"
install -m 0644 "$server_dir/felixproxy.service" "$unit"
systemd-analyze verify "$unit" --man=no --generators=no
systemctl daemon-reload
touch "$lib/installed"
echo 'Prepared. Run deploy.sh after configuring DNS and both firewalls.'
