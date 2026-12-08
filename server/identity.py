"""Provision and verify the private Linux service identity."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from accounts import FelixError, read_json, write_private

NAME = "felixproxy"
BASE = Path("/etc/felixproxy")
ACME = Path("/var/lib/felixproxy-acme")
MARKER = BASE / "identity.json"
HOME = "/nonexistent"
SHELL = "/usr/sbin/nologin"


def verify_directory(path, uid, gid, *, optional=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if optional:
            return
        raise
    if (not stat.S_ISDIR(info.st_mode) or (info.st_uid, info.st_gid) != (uid, gid)
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise FelixError(f"Unexpected owner, type or mode on {path}. Expected a private 0700 directory.")


def verify_account(account, group, recorded, *, groups, password, limits, uid_names, gid_names):
    uid_max, gid_max = limits
    if (type(recorded) is not dict or recorded != {"uid": account.pw_uid, "gid": account.pw_gid}
            or not (100 <= account.pw_uid <= uid_max and 100 <= account.pw_gid <= gid_max)
            or group.gr_gid != account.pw_gid or account.pw_dir != HOME or account.pw_shell != SHELL
            or uid_names != {NAME} or gid_names != {NAME} or set(groups) != {group.gr_gid}
            or set(group.gr_mem) - {NAME} or not password.startswith(("!", "*"))):
        raise FelixError("FelixProxy service identity has unexpected UID/GID, membership, home, shell or password state.")


def verify_processes(uid, proc=Path("/proc")):
    for process in proc.iterdir():
        if not process.name.isdecimal():
            continue
        try:
            status = (process / "status").read_text(encoding="utf-8", errors="replace")
            match = re.search(r"^Uid:[ \t]+(.+)$", status, re.MULTILINE)
            if match is None or str(uid) not in match[1].split():
                continue
            cgroups = (process / "cgroup").read_text(encoding="utf-8")
        except (FileNotFoundError, ProcessLookupError):
            continue
        if not any(line.split(":", 2)[-1] == "/system.slice/felixproxy.service"
                   for line in cgroups.splitlines()):
            raise FelixError("Unexpected process under the FelixProxy UID outside the dedicated systemd unit.")


def numeric_limits():
    values = dict(re.findall(r"^\s*(SYS_UID_MAX|SYS_GID_MAX|UID_MIN|GID_MIN)\s+(\d+)",
                             Path("/etc/login.defs").read_text(encoding="utf-8"), re.MULTILINE))
    return (int(values.get("SYS_UID_MAX", int(values.get("UID_MIN", 1000)) - 1)),
            int(values.get("SYS_GID_MAX", int(values.get("GID_MIN", 1000)) - 1)))


def verify_sudo_policy():
    sudo = Path("/usr/bin/sudo")
    if not sudo.is_file():
        return
    policy = subprocess.run([sudo, "-n", "-l", "-U", NAME], capture_output=True, text=True,
                            env={**os.environ, "LC_ALL": "C"}, timeout=5)
    denial = f"User {NAME} is not allowed to run sudo on "
    diagnostic = (policy.stdout + "\n" + policy.stderr).strip()
    # Sudo can exit 0 when root successfully queries a policy that denies the target user.
    if policy.returncode not in (0, 1) or "\n" in diagnostic or not diagnostic.startswith(denial):
        raise FelixError("FelixProxy is authorized by sudo or an explicit sudo denial could not be verified.")


def verify_identity(*, provision=False):
    import grp
    import pwd

    if provision:
        BASE.mkdir(mode=0o700, exist_ok=True)
    verify_directory(BASE, 0, 0)
    if not MARKER.exists():
        if not provision:
            raise FelixError("FelixProxy identity record is missing. Unknown identities are never adopted automatically.")
        for database in ("passwd", "group"):
            result = subprocess.run(["getent", database, NAME], stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, check=False)
            if result.returncode != 2:
                raise FelixError(f"Refusing to provision: {NAME} already exists or {database} lookup failed.")
        if os.path.lexists(ACME):
            raise FelixError("Refusing to provision over an existing ACME state directory.")
        subprocess.run(["useradd", "--system", "--user-group", "--home-dir", HOME,
                        "--no-create-home", "--shell", SHELL, NAME], check=True)
        account = pwd.getpwnam(NAME)
        recorded = {"uid": account.pw_uid, "gid": account.pw_gid}
    else:
        info = MARKER.lstat()
        if (not stat.S_ISREG(info.st_mode) or (info.st_uid, info.st_gid) != (0, 0)
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise FelixError("FelixProxy identity record has unexpected type, ownership or permissions.")
        recorded = read_json(MARKER)
        account = pwd.getpwnam(NAME)

    group = grp.getgrnam(NAME)
    shadow = subprocess.run(["getent", "shadow", NAME], check=True, capture_output=True, text=True)
    fields = shadow.stdout.split(":")
    if len(fields) < 2 or fields[0] != NAME:
        raise FelixError("Unable to verify the FelixProxy password lock.")
    verify_account(account, group, recorded, groups=os.getgrouplist(NAME, group.gr_gid),
                   password=fields[1], limits=numeric_limits(),
                   uid_names={item.pw_name for item in pwd.getpwall() if item.pw_uid == account.pw_uid},
                   gid_names={item.gr_name for item in grp.getgrall() if item.gr_gid == group.gr_gid})
    verify_sudo_policy()
    verify_processes(account.pw_uid)
    verify_directory(ACME, account.pw_uid, group.gr_gid, optional=True)
    if provision and not MARKER.exists():
        write_private(MARKER, json.dumps(recorded) + "\n")
        fd = os.open(BASE, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


if __name__ == "__main__":
    try:
        if sys.platform != "linux" or os.geteuid() != 0 or sys.argv[1:] not in (["verify"], ["provision"]):
            raise FelixError("Run identity verification as root on the prepared Linux host.")
        verify_identity(provision=sys.argv[1] == "provision")
    except FelixError as error:
        sys.exit(str(error))
    except (KeyError, OSError, subprocess.SubprocessError):
        sys.exit("Could not verify the FelixProxy account and group. Existing identities were not modified.")
