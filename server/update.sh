#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=server/common.sh
source "$(dirname -- "$0")/common.sh"
[[ $# == 1 && $1 == --apply ]] || { echo 'Usage: sudo bash server/update.sh --apply' >&2; exit 2; }
require_server
[[ -e $lib/installed ]]
check_project_files
(
    exec 9>"$base/lock"
    flock -x 9
    sync_runtime_files
)
download=''
trap '[[ -n $download ]] && rm -f -- "$download"' EXIT
if hysteria_matches_pin "$server_dir/hysteria.release" "$lib/hysteria"; then
    candidate="$lib/hysteria"
else
    download=$(mktemp)
    fetch_hysteria "$server_dir/hysteria.release" "$download"
    candidate="$download"
fi
/usr/local/sbin/felixproxy update "$candidate" "$server_dir/hysteria.release"
