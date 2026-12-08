#!/usr/bin/env bash
set -euo pipefail
[[ $# == 2 && $1 == --apply ]] || { echo 'Usage: sudo bash scripts/restore.sh --apply ARCHIVE' >&2; exit 2; }
exec /usr/local/sbin/felixproxy restore "$2"
