"""Shared credential format and local account/profile generation."""
import argparse
import json
import os
import re
import secrets
import sys
from pathlib import Path

DEFAULT_DOMAIN = "jp01.example.net"
USERNAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")
PASSWORD = re.compile(r"[A-Za-z0-9_-]{43}")
DOMAIN = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?")


class FelixError(Exception):
    pass


def settings(path):
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, sep, value = line.partition("=")
            if not sep or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key) or key in values:
                raise FelixError("Invalid or duplicate .env setting.")
            values[key] = value.strip()
    return values


def domain_name(value):
    if not isinstance(value, str) or not DOMAIN.fullmatch(value):
        raise FelixError("Use a lowercase fully qualified DNS name.")
    return value


def username(value):
    if not isinstance(value, str) or not USERNAME.fullmatch(value):
        raise FelixError("Username must use 1–32 lowercase ASCII letters, digits, _ or -, starting with a letter.")
    return value


def new_account():
    return {"enabled": True, "password": secrets.token_urlsafe(32)}


def unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise FelixError("Duplicate JSON key.")
        obj[key] = value
    return obj


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    except (OSError, UnicodeError, ValueError):
        raise FelixError("Could not read the JSON data file.") from None


def read_users(path):
    data = read_json(path)
    if not isinstance(data, dict) or set(data) != {"schema", "users"} or type(data["schema"]) is not int or data["schema"] != 1:
        raise FelixError("Unknown user database schema.")
    users = data["users"]
    if not isinstance(users, dict):
        raise FelixError("Expected a username map.")
    passwords = set()
    for name, account in users.items():
        username(name)
        if (not isinstance(account, dict) or set(account) != {"enabled", "password"}
                or type(account["enabled"]) is not bool or not isinstance(account["password"], str)
                or not PASSWORD.fullmatch(account["password"]) or account["password"] in passwords):
            raise FelixError("Invalid or duplicate account credentials.")
        passwords.add(account["password"])
    return users


def dump_users(users):
    return json.dumps({"schema": 1, "users": users}, indent=2, sort_keys=True) + "\n"


def write_private(path, content):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                   "w", encoding="utf-8", newline="\n") as output:
        output.write(content)
        output.flush()
        os.fsync(output.fileno())


def render(template, **values):
    expected = {"{{" + name + "}}" for name in values}
    if set(re.findall(r"\{\{[^{}]*\}\}", template)) != expected:
        raise FelixError("Unexpected template placeholders.")
    return re.sub(r"\{\{([A-Z]+)\}\}", lambda match: json.dumps(values[match[1]]), template)


def profiles(users, domain, template, directory, name=None):
    if name is not None:
        username(name)
        if name not in users or not users[name]["enabled"]:
            raise FelixError("No enabled account with that name.")
    selected = [user for user in sorted(users) if users[user]["enabled"] and (name is None or name == user)]
    domain_name(domain)
    for user in selected:
        path = directory / f"felix-{user}.yaml"
        write_private(path, render(template, DOMAIN=domain, AUTH=f"{user}:{users[user]['password']}"))
        print(path)


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_subparsers(dest="command", required=True)
    init = modes.add_parser("init")
    init.add_argument("output", type=Path)
    init.add_argument("count", type=int)
    init.add_argument("usernames", nargs="+")
    export = modes.add_parser("profiles")
    export.add_argument("database", type=Path)
    export.add_argument("directory", type=Path)
    export.add_argument("template", type=Path)
    export.add_argument("domain")
    export.add_argument("--user")
    args = parser.parse_args()
    if args.command == "init":
        names = [username(name) for name in args.usernames]
        if args.count < 1 or len(names) != args.count or len(set(names)) != len(names):
            raise FelixError("Supply INITIAL_USERS distinct usernames.")
        write_private(args.output, dump_users({name: new_account() for name in names}))
        print(args.output)
    else:
        profiles(read_users(args.database), args.domain, args.template.read_text(encoding="utf-8"),
                 args.directory, args.user)


if __name__ == "__main__":
    try:
        main()
    except (FelixError, OSError) as error:
        sys.exit(str(error) if isinstance(error, FelixError) else "Credential file operation failed.")
