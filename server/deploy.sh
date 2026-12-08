#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=server/common.sh
source "$(dirname -- "$0")/common.sh"
[[ $# == 3 && $1 == --apply ]] || { echo 'Usage: sudo bash server/deploy.sh --apply ENV_FILE USERS_JSON' >&2; exit 2; }
require_server
[[ -e $lib/installed ]] || bash "$server_dir/install.sh" --prepare
exec /usr/local/sbin/felixproxy deploy "$2" "$3"
