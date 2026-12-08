#!/usr/bin/env bash
set -euo pipefail
[[ $# == 0 ]] || { echo 'Usage: sudo bash scripts/backup.sh' >&2; exit 2; }
exec /usr/local/sbin/felixproxy backup
