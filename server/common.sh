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
sysctl_conf=/etc/sysctl.d/99-felixproxy.conf

check_project_files() {
    local file
    for file in felixproxy.service journald.conf sysctl.conf config.yaml.template hysteria.release manage.py identity.py probe.py ../scripts/accounts.py ../client/mihomo-template.yaml; do
        [[ -s $server_dir/$file ]] || { echo "Missing project file: $file" >&2; return 1; }
    done
}

apply_sysctl() {
    install -d -m 0755 "$(dirname -- "$sysctl_conf")"
    install -m 0644 "$server_dir/sysctl.conf" "$sysctl_conf"
    if command -v sysctl >/dev/null; then
        sysctl -p "$sysctl_conf" >/dev/null
    fi
}

sync_runtime_files() {
    install -m 0644 "$server_dir/probe.py" "$lib/probe.py"
    install -m 0600 "$server_dir/manage.py" "$server_dir/identity.py" "$server_dir/../scripts/accounts.py" \
        "$server_dir/config.yaml.template" "$server_dir/../client/mihomo-template.yaml" "$lib/"
    install -d -m 0755 "$(dirname -- "$journal")"
    install -m 0644 "$server_dir/journald.conf" "$journal"
    install -m 0644 "$server_dir/felixproxy.service" "$unit"
    systemd-analyze verify "$unit" --man=no --generators=no
    systemctl daemon-reload
    apply_sysctl
}

parse_hysteria_pin() {
    local pin=$1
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
}

hysteria_matches_pin() {
    local pin=$1 binary=$2 arch version digest
    [[ -f $binary ]] || return 1
    parse_hysteria_pin "$pin" || return 1
    printf '%s  %s\n' "$digest" "$binary" | sha256sum --check --status
}

fetch_hysteria() {
    local pin=$1 output=$2 arch version digest
    parse_hysteria_pin "$pin"
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
        --max-time 120 --output "$output" \
        "https://github.com/HyNetworks/hysteria/releases/download/app/v$version/hysteria-linux-$arch"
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
