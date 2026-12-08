#!/usr/bin/env bash
# Run explicitly inside a disposable, network-isolated Ubuntu 24.04 test guest.
set -euo pipefail
umask 077
[[ $EUID == 0 && $(hostname) == felixproxy-p0-lab && $(systemd-detect-virt --vm) == qemu ]] || {
    echo 'Requires the disposable FelixProxy QEMU guest, as root.' >&2
    exit 2
}
domain=fp-lab.example.org
case "${1:-}" in
    seed-trusted-cache)
        test "$#" -eq 1
        private=$(mktemp -d)
        trap 'rm -rf -- "$private"' EXIT
        openssl req -x509 -newkey rsa:2048 -nodes -days 90 -subj '/CN=FelixProxy isolated test CA' \
            -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign' \
            -out "$private/lab-ca.crt" -keyout "$private/lab-ca.key" >/dev/null 2>&1
        openssl req -new -newkey rsa:2048 -nodes -subj "/CN=$domain" -out "$private/leaf.csr" \
            -keyout "$private/leaf.key" >/dev/null 2>&1
        printf 'subjectAltName=DNS:%s\nextendedKeyUsage=serverAuth\n' "$domain" >"$private/leaf.ext"
        openssl x509 -req -in "$private/leaf.csr" -CA "$private/lab-ca.crt" -CAkey "$private/lab-ca.key" \
            -CAcreateserial -days 80 -extfile "$private/leaf.ext" -out "$private/leaf.crt" >/dev/null 2>&1
        install -m 0644 "$private/lab-ca.crt" /usr/local/share/ca-certificates/felixproxy-lab-only.crt
        update-ca-certificates >/dev/null
        store=/var/lib/felixproxy-acme
        issuer="$store/certificates/acme-v02.api.letsencrypt.org-directory"
        install -d -m 0700 -o felixproxy -g felixproxy "$store" "$store/certificates" "$issuer" "$issuer/$domain"
        printf '{"sans":["%s"],"issuer_data":{}}\n' "$domain" >"$private/leaf.json"
        for extension in crt key json; do
            install -m 0600 -o felixproxy -g felixproxy "$private/leaf.$extension" "$issuer/$domain/$domain.$extension"
        done
        ;;
    crash)
        test "$#" -eq 2
        case "$2" in switched|new_started) ;; *) exit 2 ;; esac
        FELIX_LAB_POINT="$2" /usr/bin/python3 -B - <<'PY'
import fcntl
import os
import signal
import sys

sys.path.insert(0, "/usr/local/lib/felixproxy")
import manage

with (manage.BASE / "lock").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    manage.verify_identity()
    users, settings = manage.load_state()
    assert settings["NODE_DOMAIN"] == "fp-lab.example.org"
    manage.mutate(users, "add", "crashcandidate")
    checkpoint = os.environ["FELIX_LAB_POINT"]
    phase, activate = manage.phase, manage.activate

    def end_process():
        os.kill(os.getpid(), signal.SIGKILL)

    def phase_hook(record, name, **options):
        phase(record, name, **options)
        if name == checkpoint:
            end_process()

    def activate_hook(generation):
        activate(generation)
        if checkpoint == "new_started":
            end_process()

    manage.phase, manage.activate = phase_hook, activate_hook
    manage.apply(users, settings)
PY
        echo 'Expected SIGKILL checkpoint was not reached.' >&2
        exit 1
        ;;
    revoke-check)
        test "$#" -eq 1
        felixproxy disable labfirst
        /usr/bin/python3 -B - <<'PY'
import sys

sys.path.insert(0, "/usr/local/lib/felixproxy")
import manage
import probe

users, settings = manage.load_state()
domain = settings["NODE_DOMAIN"]
assert domain == "fp-lab.example.org"
probe.check(manage.BINARY, domain, "labcontrol", users["labcontrol"]["password"], timeout=6)
try:
    probe.check(manage.BINARY, domain, "labfirst", users["labfirst"]["password"], timeout=3)
except probe.ProbeError:
    pass
else:
    raise RuntimeError("Revoked credential authenticated")
PY
        felixproxy enable labfirst
        echo 'Real systemd revocation and control account verified.'
        ;;
    acme-failure)
        test "$#" -eq 1
        /usr/bin/python3 -B - <<'PY'
import fcntl
import sys

sys.path.insert(0, "/usr/local/lib/felixproxy")
import manage

with (manage.BASE / "lock").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    manage.verify_identity()
    users, settings = manage.load_state()
    assert settings["NODE_DOMAIN"] == "fp-lab.example.org"
    old = manage.current_target()
    try:
        manage.apply(users, {**settings, "NODE_DOMAIN": "fp-denied.example.org"})
    except manage.FelixError as error:
        assert "Previous state restored" in str(error)
    else:
        raise RuntimeError("Missing certificate and blocked ACME was accepted")
    assert manage.current_target() == old
    manage.wait_ready()
    print("ACME failure did not commit. Previous state is authenticated and ready.")
PY
        ;;
    *)
        echo 'Usage: sudo bash tests/ubuntu-lab.sh seed-trusted-cache|crash POINT|revoke-check|acme-failure' >&2
        exit 2
        ;;
esac
