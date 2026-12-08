"""Preview an A-record change offline. Cloudflare writes require explicit confirmation."""
import argparse
import ipaddress
import json
import os
import re
import sys
from pathlib import Path
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from accounts import DEFAULT_DOMAIN, FelixError, domain_name, settings


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def ipv4(text):
    try:
        address = ipaddress.IPv4Address(text)
    except ValueError:
        raise argparse.ArgumentTypeError("Expected a public IPv4 address.") from None
    if not address.is_global or address.is_multicast:
        raise argparse.ArgumentTypeError("Expected a public IPv4 address.")
    return str(address)


def cloudflare(method, url, token, data=None):
    request = Request(url, data=json.dumps(data).encode() if data is not None else None,
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                      method=method)
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            payload = json.load(response)
        if payload["success"] and isinstance(payload["result"], dict):
            return payload["result"]
    except (URLError, OSError, ValueError, KeyError):
        pass
    raise FelixError("Cloudflare request failed. Check the record in the console before retrying.")


def update(args):
    values = settings(args.env)
    provider = values.get("DNS_PROVIDER", "manual")
    host = domain_name(values.get("NODE_DOMAIN", DEFAULT_DOMAIN))
    if provider not in ("manual", "cloudflare"):
        raise FelixError("DNS_PROVIDER must be manual or cloudflare.")
    print(f"{provider}: {host} A {args.old_ip} -> {args.new_ip}, TTL 300, DNS Only")
    if not args.apply:
        return
    if provider == "manual":
        raise FelixError("Apply this change in the authoritative DNS provider console.")
    zone, record = values.get("CF_ZONE_ID", ""), values.get("CF_RECORD_ID", "")
    token = os.environ.get("CF_API_TOKEN", "")
    if not all(re.fullmatch(r"[a-fA-F0-9]{32}", value) for value in (zone, record)) or not token:
        raise FelixError("Set the zone ID, record ID and CF_API_TOKEN process environment variable.")
    expected = f"{host} {args.new_ip}"
    if not sys.stdin.isatty() or input(f"Type {expected} to confirm: ") != expected:
        raise FelixError("DNS change cancelled.")
    url = f"https://api.cloudflare.com/client/v4/zones/{zone}/dns_records/{record}"
    current = cloudflare("GET", url, token)
    if ((current.get("type"), current.get("name"), current.get("content"))
            != ("A", host, args.old_ip)):
        raise FelixError("Current record type, name or IPv4 differs from the expected record.")
    changed = cloudflare("PATCH", url, token, {"content": args.new_ip, "ttl": 300, "proxied": False})
    if (changed.get("name"), changed.get("type"), changed.get("content"), changed.get("ttl"),
            changed.get("proxied")) != (host, "A", args.new_ip, 300, False):
        raise FelixError("Unexpected provider response. Verify the record in the console.")
    print("Cloudflare confirmed the A record update.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", type=Path, default=Path(__file__).resolve().parent.parent / ".env")
    parser.add_argument("--old-ip", required=True, type=ipv4)
    parser.add_argument("--new-ip", required=True, type=ipv4)
    parser.add_argument("--apply", action="store_true")
    try:
        update(parser.parse_args())
    except (FelixError, OSError, EOFError) as error:
        sys.exit(str(error) if isinstance(error, FelixError) else "DNS operation failed.")
