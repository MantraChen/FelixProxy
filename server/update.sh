#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=server/common.sh
source "$(dirname -- "$0")/common.sh"
[[ $# == 1 && $1 == --apply ]] || { echo 'Usage: sudo bash server/update.sh --apply' >&2; exit 2; }
require_server
[[ -e $lib/installed ]]
download=$(mktemp)
trap 'rm -f -- "$download"' EXIT
fetch_hysteria "$server_dir/hysteria.release" "$download"
/usr/local/sbin/felixproxy update "$download" "$server_dir/hysteria.release"
