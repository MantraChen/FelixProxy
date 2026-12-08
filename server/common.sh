#!/usr/bin/env bash
# shellcheck shell=bash
# Variables are consumed by the entrypoint scripts that source this file.
# shellcheck disable=SC2034
set -euo pipefail
umask 077

require_server() {
    if [[ $(uname -s) != Linux || $EUID != 0 || ! -d /run/systemd/system ]]; then
        echo 'Requires root on an Ubuntu 24.04 systemd host.' >&2
        exit 1
    fi
    # shellcheck disable=SC1091
    source /etc/os-release
    if [[ $ID != ubuntu || $VERSION_ID != 24.04 ]]; then
        echo 'Requires Ubuntu 24.04.' >&2
        exit 1
    fi
}

server_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
lib=/usr/local/lib/felixproxy
base=/etc/felixproxy
unit=/etc/systemd/system/felixproxy.service
journal=/etc/systemd/journald@felixproxy.conf.d/10-felixproxy.conf

fetch_hysteria() {
    local pin=$1 output=$2 arch version digest
    case "$(uname -m)" in
        x86_64) arch=amd64 ;;
        aarch64) arch=arm64 ;;
        *) echo 'Unsupported CPU architecture.' >&2; return 1 ;;
    esac
    version=$(sed -n 's/^version=//p' "$pin")
    digest=$(sed -n "s/^$arch=//p" "$pin")
    [[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && $digest =~ ^[0-9a-f]{64}$ ]] || {
        echo 'Invalid Hysteria release pin.' >&2; return 1;
    }
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
        --max-time 120 --output "$output" \
        "https://github.com/apernet/hysteria/releases/download/app/v$version/hysteria-linux-$arch"
    printf '%s  %s\n' "$digest" "$output" | sha256sum --check --status
    chmod 0755 "$output"
}

check_ports() {
    local udp tcp
    udp=$(ss -H -lun 'sport = :443')
    tcp=$(ss -H -ltn 'sport = :80')
    if [[ -n $udp || -n $tcp ]]; then
        echo 'TCP 80 or UDP 443 is already occupied.' >&2
        return 1
    fi
}
