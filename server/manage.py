"""Root-only FelixProxy state management on Ubuntu."""
import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path, PurePosixPath

import yaml

if not Path(__file__).with_name("accounts.py").is_file():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from accounts import (DEFAULT_DOMAIN, FelixError, domain_name, dump_users, new_account,
                      profiles, read_json, read_users, render, settings, username, write_private)
from probe import ProbeError, check_config
from identity import verify_directory, verify_identity

LIB = Path(__file__).resolve().parent
BASE = Path("/etc/felixproxy")
ACME_CONFIG_PATH = "/var/lib/felixproxy-acme"
ACME = Path(ACME_CONFIG_PATH)
UNIT = Path("/etc/systemd/system/felixproxy.service")
JOURNAL = Path("/etc/systemd/journald@felixproxy.conf.d/10-felixproxy.conf")
BINARY = LIB / "hysteria"
PIN = LIB / "hysteria.release"
SERVICE = "felixproxy.service"
MAX_BACKUPS = 10
START_PHASES = {"starting": "new", "rollback_starting": "old"}
TERMINAL_PHASES = {"committed": "new", "rolled_back": "old"}
PHASES = {"prepared", "stopped", "switched", "rolling_back"} | START_PHASES.keys() | TERMINAL_PHASES.keys()


def run(*args, check=True, timeout=40):
    return subprocess.run(args, check=check, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=timeout).stdout.strip()


def systemctl(command):
    try:
        run("systemctl", command, SERVICE, timeout=135 if command in ("start", "restart") else 45)
    except subprocess.TimeoutExpired:
        raise FelixError(f"systemd {command} timed out. Inspect the FelixProxy journal.") from None
    except subprocess.CalledProcessError:
        if command == "start":
            raise FelixError("systemd startup or QUIC/TLS readiness failed. Inspect the FelixProxy journal.") from None
        raise


def active_pid():
    state = run("systemctl", "show", "-p", "ActiveState", "-p", "MainPID", "--value", SERVICE)
    values = state.splitlines()
    return next((int(value) for value in values if value.isdigit()), 0) if "active" in values else 0


def service_requested():
    state = run("systemctl", "show", "-p", "ActiveState", "--value", SERVICE)
    return state in {"activating", "active", "reloading"}


def owns_udp(pid, port=None):
    args = ["ss", "-H", "-lunp"]
    if port is not None:
        args.append(f"sport = :{port}")
    return f"pid={pid}," in run(*args)


def wait_ready(seconds=12):
    pid = active_pid()
    if not pid:
        raise FelixError("Service is not active after systemd startup and its readiness probe.")
    try:
        check_config(BASE / "current/config.yaml", BINARY, pid, seconds)
    except ProbeError as error:
        raise FelixError(str(error)) from None


def server_config(users, options):
    domain = domain_name(options.get("NODE_DOMAIN"))
    email = options.get("ACME_EMAIL")
    if not isinstance(email, str) or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise FelixError("Set ACME_EMAIL to a valid contact email.")
    # The database writer sorts keys. Render the same YAML before and after reloading it.
    enabled = {name: account["password"] for name, account in sorted(users.items()) if account["enabled"]}
    config = render((LIB / "config.yaml.template").read_text(encoding="utf-8"),
                    DOMAIN=domain, EMAIL=email, USERPASS=enabled)
    expected = {
        "listen": "0.0.0.0:443",
        "acme": {"domains": [domain], "email": email, "ca": "letsencrypt",
                 "listenHost": "0.0.0.0", "dir": ACME_CONFIG_PATH, "type": "http", "http": {"altPort": 80}},
        "auth": {"type": "userpass", "userpass": enabled},
        "bandwidth": {"up": "200 mbps", "down": "100 mbps"},
        "masquerade": {"type": "proxy", "proxy": {"url": "https://news.ycombinator.com/", "rewriteHost": True}},
        "acl": {"rules": [{"outbound": "reject", "match":
                          'cidr("0.0.0.0/8") || cidr("10.0.0.0/8") || cidr("100.64.0.0/10") || '
                          'cidr("127.0.0.0/8") || cidr("169.254.0.0/16") || cidr("172.16.0.0/12") || '
                          'cidr("192.168.0.0/16") || cidr("224.0.0.0/4") || cidr("240.0.0.0/4") || '
                          'cidr("::/128") || cidr("::1/128") || cidr("64:ff9b::/96") || '
                          'cidr("fc00::/7") || cidr("fe80::/10") || cidr("ff00::/8") || '
                          'domain("metadata.google.internal") || suffix("internal")'}]},
    }
    try:
        loaded = yaml.safe_load(config)
    except yaml.YAMLError:
        raise FelixError("Server YAML parsing failed.") from None
    if loaded != expected:
        raise FelixError("Server template does not match the supported configuration.")
    return config, expected, bool(enabled)


def read_release_pin(path):
    values = {}
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        raise FelixError("Could not read the Hysteria release pin.") from None
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or key not in {"version", "amd64", "arm64"} or key in values:
            raise FelixError("Invalid or duplicate Hysteria release pin.")
        values[key] = value.strip()
    if (set(values) != {"version", "amd64", "arm64"}
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", values["version"])
            or not all(re.fullmatch(r"[0-9a-f]{64}", values[arch]) for arch in ("amd64", "arm64"))):
        raise FelixError("Invalid Hysteria release pin.")
    return values


def native_check(config, binary):
    with tempfile.TemporaryDirectory(prefix="felixproxy-check-") as path:
        directory = Path(path)
        cert, key = directory / "cert.pem", directory / "key.pem"
        run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-subj", "/CN=localhost", "-days", "1", "-out", cert, "-keyout", key)
        sample = {**config, "listen": "127.0.0.1:0", "tls": {"cert": str(cert), "key": str(key)},
                  "auth": {"type": "userpass", "userpass": {"check": "a" * 43}}}
        del sample["acme"]
        check_path = directory / "check.yaml"
        write_private(check_path, yaml.safe_dump(sample))
        kwargs = {}
        if sys.platform == "linux" and os.geteuid() == 0:
            import pwd
            account = pwd.getpwnam("felixproxy")
            for item in (cert, key, check_path, directory):
                os.chown(item, account.pw_uid, account.pw_gid)
            kwargs = {
                "user": account.pw_uid,
                "group": account.pw_gid,
                "extra_groups": [],
                "env": {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"},
            }
        with subprocess.Popen([binary, "server", "--config", check_path, "--disable-update-check"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs) as probe:
            try:
                deadline = time.monotonic() + 8
                while probe.poll() is None and time.monotonic() < deadline:
                    if owns_udp(probe.pid):
                        time.sleep(0.25)
                        if probe.poll() is None and owns_udp(probe.pid):
                            return
                    time.sleep(0.1)
                raise FelixError("Hysteria rejected the local validation config.")
            finally:
                if probe.poll() is None:
                    probe.terminate()
                    try:
                        probe.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        probe.kill()
                        probe.wait(timeout=3)


def sync_dir(path):
    with_fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(with_fd)
    finally:
        os.close(with_fd)


def atomic_copy(source, destination, mode):
    fd, name = tempfile.mkstemp(dir=destination.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as output, source.open("rb") as incoming:
            shutil.copyfileobj(incoming, output)
            os.fchmod(output.fileno(), mode)
            output.flush()
            os.fsync(output.fileno())
        temp.replace(destination)
        sync_dir(destination.parent)
    finally:
        temp.unlink(missing_ok=True)


def directory_exists(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(mode):
        raise FelixError("Expected a real ACME state directory.")
    return True


def durable_rename(source, target):
    source.rename(target)
    sync_dir(source.parent)
    if source.parent != target.parent:
        sync_dir(target.parent)


def switch_acme(stage):
    if directory_exists(ACME):
        durable_rename(ACME, stage / "previous")
    durable_rename(stage / "incoming", ACME)


def rollback_acme(stage, had_acme):
    previous = stage / "previous"
    incoming = stage / "incoming"
    live = directory_exists(ACME)
    if directory_exists(previous):
        if live:
            durable_rename(ACME, stage / "rejected")
        durable_rename(previous, ACME)
    elif had_acme is False and not directory_exists(incoming) and live:
        durable_rename(ACME, stage / "rejected")


def verify_acme_owner(path, *, optional=False):
    owner = read_json(BASE / "identity.json")
    verify_directory(path, owner["uid"], owner["gid"], optional=optional)


def switch(target):
    current = BASE / "current"
    if target is None:
        current.unlink(missing_ok=True)
    else:
        temporary = BASE / "current.next"
        temporary.unlink(missing_ok=True)
        temporary.symlink_to(target)
        temporary.replace(current)
    sync_dir(BASE)


def activate(generation):
    if generation and (BASE / generation / "has-enabled-users").exists():
        run("systemctl", "reset-failed", SERVICE, check=False)
        systemctl("start")
        if not active_pid():
            raise FelixError("systemd start did not complete its authenticated readiness check.")
    else:
        systemctl("stop")
        if active_pid():
            raise FelixError("Failed to stop the proxy.")


def current_target():
    current = BASE / "current"
    return os.readlink(current) if current.is_symlink() else None


def process_identity(pid):
    try:
        fields = (Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
        if fields[0] not in {"Z", "X"}:
            return [pid, fields[19], Path("/proc/sys/kernel/random/boot_id").read_text().strip()]
    except (FileNotFoundError, ProcessLookupError, IndexError, PermissionError):
        pass
    return None


def transaction(directory):
    if not directory.exists():
        return None
    record = read_json(directory / "transaction.json")
    generation = re.compile(r"generations/state-[a-zA-Z0-9_-]+")
    stage = record.get("acme_stage") if isinstance(record, dict) else None
    if (not isinstance(record, dict) or record.get("schema") != 2
            or not isinstance(record.get("phase"), str) or record["phase"] not in PHASES
            or not isinstance(record.get("new"), str) or not generation.fullmatch(record["new"])
            or (record.get("old") is not None and (not isinstance(record["old"], str)
                or not re.fullmatch(r"generations/[a-zA-Z0-9_-]+", record["old"])))
            or (stage is not None and (not isinstance(stage, str)
                or not re.fullmatch(r"\.felixproxy-acme-[a-zA-Z0-9_-]+", stage)))
            or type(record.get("update")) is not bool or type(record.get("old_running")) is not bool
            or type(record.get("start_new")) is not bool or record.get("had_acme") not in (None, True, False)):
        raise FelixError("Unrecognized pending transaction. Keep the proxy stopped and inspect the private state.")
    return record


def phase(record, name, *, directory=None, **details):
    directory = directory if directory is not None else BASE / "pending"
    data = {**record, **details, "phase": name}
    temporary = directory / "transaction.next"
    temporary.unlink(missing_ok=True)
    write_private(temporary, json.dumps(data) + "\n")
    temporary.replace(directory / "transaction.json")
    sync_dir(directory)
    record.update(data)


def service_gate():
    record = transaction(BASE / "pending")
    if not record:
        return
    name = record["phase"]
    if name in TERMINAL_PHASES and current_target() == record[TERMINAL_PHASES[name]]:
        return
    owner = record.get("owner")
    if (name in START_PHASES and current_target() == record[START_PHASES[name]]
            and isinstance(owner, list) and len(owner) == 3 and type(owner[0]) is int
            and owner[0] > 0 and process_identity(owner[0]) == owner):
        return
    raise FelixError("FelixProxy stopped: unfinished transaction. Run sudo felixproxy recover.")


def retire_transaction(record):
    pending = BASE / "pending"
    discarded = BASE / ("cleanup-" + Path(record["new"]).name)
    durable_rename(pending, discarded)


def cleanup():
    try:
        for discarded in BASE.glob("cleanup-state-*"):
            marker = discarded / "transaction.json"
            # After this marker is removed there can only be an empty cleanup shell.
            if not marker.exists():
                discarded.rmdir()
                continue
            record = transaction(discarded)
            if record["phase"] not in TERMINAL_PHASES:
                raise FelixError("Unexpected cleanup record.")
            if record["acme_stage"]:
                stage = ACME.parent / record["acme_stage"]
                if directory_exists(stage):
                    shutil.rmtree(stage)
                    sync_dir(stage.parent)
            for name in ("old-binary", "old-pin", "transaction.next"):
                (discarded / name).unlink(missing_ok=True)
            marker.unlink()
            discarded.rmdir()
            sync_dir(BASE)
        if not (BASE / "pending").exists() and (BASE / "pending.next").exists():
            shutil.rmtree(BASE / "pending.next")
        if (BASE / "generations").is_dir():
            trim_generations()
        return True
    except (OSError, FelixError):
        return False


def finish_transaction(record):
    status = "COMMITTED" if record["phase"] == "committed" else "ROLLED_BACK"
    try:
        retire_transaction(record)
    except OSError:
        print(f"{status} CLEANUP_PENDING", file=sys.stderr)
        return
    print(status if cleanup() else f"{status} CLEANUP_PENDING", file=sys.stderr)


def recover():
    pending = BASE / "pending"
    try:
        record = transaction(pending)
    except (FelixError, OSError, TypeError):
        systemctl("stop")
        raise
    if record is None:
        return
    if record["phase"] in TERMINAL_PHASES:
        if current_target() != record[TERMINAL_PHASES[record["phase"]]]:
            systemctl("stop")
            raise FelixError("Terminal transaction disagrees with current state. Proxy stopped.")
        sync_dir(pending)
        finish_transaction(record)
        return
    try:
        phase(record, "rolling_back", owner=None)
    finally:
        systemctl("stop")
    if record["update"]:
        atomic_copy(pending / "old-binary", BINARY, 0o755)
        atomic_copy(pending / "old-pin", PIN, 0o600)
    if record["acme_stage"]:
        stage = ACME.parent / record["acme_stage"]
        previous = stage / "previous"
        if record["had_acme"]:
            original = previous if directory_exists(previous) else ACME
            verify_acme_owner(original)
            if original.lstat().st_ino != record.get("acme_inode"):
                raise FelixError("The saved ACME directory identity changed. Proxy remains stopped.")
        rollback_acme(stage, record["had_acme"])
    switch(record["old"])
    old = record["old"]
    old_enabled = old and (BASE / old / "has-enabled-users").exists()
    if old_enabled and record["old_running"]:
        phase(record, "rollback_starting", owner=process_identity(os.getpid()))
    if not old_enabled or record["old_running"]:
        activate(old)
    phase(record, "rolled_back", owner=None)
    finish_transaction(record)
    print("Previous state restored.", file=sys.stderr)


def trim_generations():
    directory = BASE / "generations"
    target = current_target()
    keep = Path(target).name if target else None
    previous = sorted((path for path in directory.iterdir() if path.name != keep),
                      key=lambda path: path.stat().st_mtime_ns, reverse=True)
    for path in previous[4:]:
        shutil.rmtree(path)


def apply(users, options, binary=None, pin=None, acme_stage=None):
    config, model, enabled = server_config(users, options)
    if enabled:
        native_check(model, binary or BINARY)
    directory = BASE / "generations"
    directory.mkdir(mode=0o700, exist_ok=True)
    generation = Path(tempfile.mkdtemp(prefix="state-", dir=directory))
    write_private(generation / "users.json", dump_users(users))
    write_private(generation / "settings.json", json.dumps(options) + "\n")
    write_private(generation / "config.yaml", config)
    if enabled:
        write_private(generation / "has-enabled-users", "")
    sync_dir(generation)
    sync_dir(directory)

    old = current_target()
    target = generation.relative_to(BASE).as_posix()
    stage_name = acme_stage.name if acme_stage else None
    pending = BASE / "pending"
    if pending.exists():
        raise FelixError("A transaction is still pending. Run sudo felixproxy recover before making changes.")
    preparing = BASE / "pending.next"
    if preparing.exists():
        shutil.rmtree(preparing)  # Never published, so this directory cannot authorize a service start.
    preparing.mkdir(mode=0o700)
    if binary:
        atomic_copy(BINARY, preparing / "old-binary", 0o755)
        atomic_copy(PIN, preparing / "old-pin", 0o600)
    old_enabled = bool(old and (BASE / old / "has-enabled-users").exists())
    old_running = service_requested() if old_enabled else False
    record = {"schema": 2, "old": old, "new": target, "update": bool(binary), "acme_stage": stage_name,
              "old_running": old_running, "start_new": bool(enabled and (not old_enabled or old_running)),
              "had_acme": None, "owner": None}
    phase(record, "prepared", directory=preparing)
    durable_rename(preparing, pending)
    try:
        # Keep old disk and runtime state aligned until systemd has fully stopped the old invocation.
        systemctl("stop")
        had_acme = directory_exists(ACME) if stage_name else None
        phase(record, "stopped", had_acme=had_acme,
              acme_inode=ACME.lstat().st_ino if had_acme else None)
        if acme_stage:
            verify_acme_owner(ACME, optional=True)
            verify_acme_owner(acme_stage / "incoming")
            switch_acme(acme_stage)
        if binary:
            atomic_copy(binary, BINARY, 0o755)
            atomic_copy(pin, PIN, 0o600)
        switch(target)
        phase(record, "switched")
        if record["start_new"]:
            phase(record, "starting", owner=process_identity(os.getpid()))
            activate(target)
    except (FelixError, OSError, subprocess.SubprocessError, KeyboardInterrupt) as error:
        try:
            recover()
        except (FelixError, OSError, subprocess.SubprocessError):
            raise FelixError("Change failed and rollback could not be verified. Pending recovery retained.") from None
        detail = f" {error}" if isinstance(error, FelixError) else ""
        raise FelixError(f"Change failed. Previous state restored.{detail}") from None
    try:
        phase(record, "committed", owner=None)
    except (OSError, KeyboardInterrupt):
        systemctl("stop")
        raise FelixError("Commit durability is uncertain. Proxy stopped; run sudo felixproxy recover.") from None
    finish_transaction(record)


def load_state():
    current = BASE / "current"
    options = read_json(current / "settings.json")
    if not isinstance(options, dict):
        raise FelixError("Invalid server settings.")
    return read_users(current / "users.json"), options


def prepare_acme_tree(directory):
    # Only an extracted, link-free archive below a root-only staging directory enters here.
    import pwd
    account = pwd.getpwnam("felixproxy")
    entries = sorted(directory.rglob("*"), key=lambda path: len(path.parts), reverse=True)
    for path in [*entries, directory]:
        mode = path.lstat().st_mode
        if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise FelixError("Unexpected ACME archive member type.")
        path.chmod(0o700 if stat.S_ISDIR(mode) else 0o600)
        os.chown(path, account.pw_uid, account.pw_gid, follow_symlinks=False)
        if stat.S_ISDIR(mode):
            sync_dir(path)
        else:
            with path.open("rb") as file:
                os.fsync(file.fileno())


def archive_acme(archive, path):
    if sys.platform != "linux":
        # Only non-privileged fixture tests call backup outside the guarded Linux CLI.
        archive.add(path, arcname="acme")
        return

    def add_entry(name, arcname, parent=None):
        fd = os.open(name, os.O_PATH | os.O_NOFOLLOW, dir_fd=parent)
        try:
            info = os.fstat(fd)
            if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise FelixError("ACME backup refused a link or non-regular state entry.")
            entry = tarfile.TarInfo(arcname)
            entry.mode = stat.S_IMODE(info.st_mode)
            entry.mtime = int(info.st_mtime)
            entry.uid, entry.gid = info.st_uid, info.st_gid
            # Reopen the same inode through procfs only after verifying its type.
            if stat.S_ISDIR(info.st_mode):
                entry.type = tarfile.DIRTYPE
                archive.addfile(entry)
                directory = os.open(f"/proc/self/fd/{fd}", os.O_RDONLY | os.O_DIRECTORY)
                try:
                    for child in sorted(os.listdir(directory)):
                        add_entry(child, f"{arcname}/{child}", directory)
                finally:
                    os.close(directory)
            else:
                entry.size = info.st_size
                with open(f"/proc/self/fd/{fd}", "rb") as file:
                    archive.addfile(entry, file)
        finally:
            os.close(fd)

    add_entry(path, "acme")


def archive_files():
    current = BASE / "current"
    return {
        "state/users.json": current / "users.json",
        "state/settings.json": current / "settings.json",
        "state/config.yaml": current / "config.yaml",
        "system/felixproxy.service": UNIT,
        "system/journald.conf": JOURNAL,
        "system/hysteria.release": PIN,
    }


def trim_backups(keep=MAX_BACKUPS):
    backups = BASE / "backups"
    if not backups.is_dir():
        return
    archives = sorted(backups.glob("felixproxy-*.tar.gz"),
                      key=lambda path: path.stat().st_mtime_ns, reverse=True)
    for path in archives[keep:]:
        path.unlink(missing_ok=True)
    sync_dir(backups)


def backup():
    backups = BASE / "backups"
    backups.mkdir(mode=0o700, exist_ok=True)
    fd, path = tempfile.mkstemp(dir=backups, prefix=".partial-")
    partial = Path(path)
    try:
        with os.fdopen(fd, "wb") as output:
            with tarfile.open(fileobj=output, mode="w:gz") as archive:
                for name, path in archive_files().items():
                    archive.add(path, arcname=name, recursive=False)
                if directory_exists(ACME):
                    archive_acme(archive, ACME)
            output.flush()
            os.fsync(output.fileno())
        destination = backups / f"felixproxy-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{time.time_ns()}.tar.gz"
        partial.replace(destination)
        sync_dir(backups)
    finally:
        partial.unlink(missing_ok=True)
    trim_backups()
    print(destination)


def extract_backup(path, destination):
    fixed = set(archive_files())
    with tarfile.open(path, "r:gz") as archive:
        members = archive.getmembers()
        seen = set()
        for member in members:
            name = PurePosixPath(member.name)
            canonical = str(name)
            if (not name.parts or name.is_absolute() or "\\" in member.name or ".." in name.parts
                    or canonical != member.name or canonical in seen
                    or not (member.isfile() or member.isdir())):
                raise FelixError("Unexpected archive path or member type.")
            seen.add(canonical)
            if canonical in fixed and member.isfile():
                continue
            if name.parts[0] != "acme" or (canonical == "acme" and not member.isdir()):
                raise FelixError("Unexpected backup member.")
        if not fixed <= seen:
            raise FelixError("Incomplete backup.")
        archive.extractall(destination, members=members, filter="data")


def restore(path):
    stage = Path(tempfile.mkdtemp(prefix=".felixproxy-acme-", dir=ACME.parent))
    try:
        extracted = stage / "archive"
        extracted.mkdir(mode=0o700)
        extract_backup(path, extracted)
        for name, current in archive_files().items():
            if name.startswith("system/") and (extracted / name).read_bytes() != current.read_bytes():
                raise FelixError("Prepare the matching FelixProxy unit, journald configuration and release before restoring.")
        users = read_users(extracted / "state/users.json")
        options = read_json(extracted / "state/settings.json")
        if not isinstance(options, dict):
            raise FelixError("Invalid archived server settings.")
        if (extracted / "state/config.yaml").read_text(encoding="utf-8") != server_config(users, options)[0]:
            raise FelixError("Archived server config disagrees with archived account data.")
        existing = current_target() is not None
        if existing:
            backup()
        incoming = stage / "incoming"
        if directory_exists(extracted / "acme"):
            durable_rename(extracted / "acme", incoming)
        else:
            incoming.mkdir(mode=0o700)
        prepare_acme_tree(incoming)
        if not existing:
            systemctl("enable")
        apply(users, options, acme_stage=stage)
    finally:
        # A published journal owns its staging directory even when commit cleanup failed.
        if not (BASE / "pending").exists() and not any(BASE.glob("cleanup-state-*")) and stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


def install_options(env):
    values = settings(env)
    return {"NODE_DOMAIN": values.get("NODE_DOMAIN", DEFAULT_DOMAIN),
            "ACME_EMAIL": values.get("ACME_EMAIL", "")}


def mutate(users, action, name):
    username(name)
    if action == "add":
        if name in users:
            raise FelixError("Account already exists.")
        users[name] = new_account()
    elif name not in users:
        raise FelixError("Account not found.")
    elif action == "delete":
        del users[name]
    elif action == "reset-password":
        users[name]["password"] = new_account()["password"]
    else:
        users[name]["enabled"] = action == "enable"


def healthcheck():
    users, options = load_state()
    config, _, enabled = server_config(users, options)
    if (BASE / "current/config.yaml").read_text(encoding="utf-8") != config:
        raise FelixError("Runtime config disagrees with account data.")
    if enabled:
        wait_ready()
        print("Service active with verified TLS and userpass over loopback QUIC.")
    elif active_pid():
        raise FelixError("Service must be stopped when there are no enabled accounts.")
    else:
        print("No enabled accounts. Service stopped.")


def handle(args):
    command = args.command
    if command == "cleanup":
        record = transaction(BASE / "pending")
        if record and record["phase"] not in TERMINAL_PHASES:
            raise FelixError("Transaction requires recovery before cleanup. Run sudo felixproxy recover.")
        if record:
            recover()
        print("CLEANUP_COMPLETE" if not (BASE / "pending").exists() and cleanup() else "CLEANUP_PENDING")
        return
    recover()
    if command == "deploy":
        options = install_options(args.env)
        if (BASE / "current").is_symlink():
            # Never overwrite the authoritative database with the original bootstrap data.
            users, current_options = load_state()
            if options != current_options:
                raise FelixError("Already deployed with different settings. Use the documented migration procedure.")
            if not active_pid() and any(account["enabled"] for account in users.values()):
                activate(os.readlink(BASE / "current"))
            healthcheck()
        else:
            users = read_users(args.database)
            if not any(account["enabled"] for account in users.values()):
                raise FelixError("Bootstrap database must contain at least one enabled account.")
            if run("ss", "-H", "-ltn", "sport = :80") or run("ss", "-H", "-lun", "sport = :443"):
                raise FelixError("TCP 80 or UDP 443 is already occupied.")
            systemctl("enable")
            apply(users, options)
    elif command == "restore":
        restore(args.archive)
    elif command == "backup":
        backup()
    elif command == "healthcheck":
        healthcheck()
    elif command == "recover":
        if (BASE / "pending").exists():
            print("CLEANUP_PENDING")
        else:
            print("No pending transaction.")
    else:
        users, options = load_state()
        if command == "update":
            values = read_release_pin(args.pin)
            arch = {"x86_64": "amd64", "aarch64": "arm64"}[os.uname().machine]
            with args.binary.open("rb") as candidate:
                digest = hashlib.file_digest(candidate, "sha256").hexdigest()
            if digest != values[arch]:
                raise FelixError("Binary hash does not match the release pin.")
            same_binary = PIN.read_bytes() == args.pin.read_bytes() and BINARY.read_bytes() == args.binary.read_bytes()
            rendered, _, _ = server_config(users, options)
            same_config = (BASE / "current/config.yaml").read_text(encoding="utf-8") == rendered
            if same_binary and same_config:
                healthcheck()
                return
            backup()
            if same_binary:
                apply(users, options)
            else:
                apply(users, options, binary=args.binary, pin=args.pin)
        elif command in ("show", "list"):
            names = [username(args.user)] if command == "show" else sorted(users)
            for name in names:
                if name not in users:
                    raise FelixError("Account not found.")
                print(name, "enabled" if users[name]["enabled"] else "disabled", sep="\t")
        elif command == "export":
            directory = Path(tempfile.mkdtemp(prefix="export-", dir=BASE))
            profiles(users, options["NODE_DOMAIN"], (LIB / "mihomo-template.yaml").read_text(encoding="utf-8"),
                     directory, args.user)
        else:
            previous = dump_users(users)
            mutate(users, command, args.user)
            if dump_users(users) != previous:
                apply(users, options)
            else:
                healthcheck()
            print("Account change applied.")


def main():
    parser = argparse.ArgumentParser(prog="felixproxy")
    modes = parser.add_subparsers(dest="command", required=True)
    for name in ("add", "show", "enable", "disable", "delete", "reset-password", "export"):
        modes.add_parser(name).add_argument("user")
    for name in ("list", "backup", "healthcheck", "recover", "cleanup"):
        mode = modes.add_parser(name)
        if name in ("healthcheck", "backup"):
            mode.add_argument("--lock-held", action="store_true", help=argparse.SUPPRESS)
    modes.add_parser("restore").add_argument("archive", type=Path)
    mode = modes.add_parser("deploy")
    mode.add_argument("env", type=Path)
    mode.add_argument("database", type=Path)
    mode = modes.add_parser("update")
    mode.add_argument("binary", type=Path)
    mode.add_argument("pin", type=Path)
    modes.add_parser("service-gate", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if (sys.platform != "linux" or os.geteuid() != 0 or not Path("/run/systemd/system").is_dir()
            or platform.freedesktop_os_release().get("ID") != "ubuntu"
            or platform.freedesktop_os_release().get("VERSION_ID") != "24.04"
            or not (LIB / "installed").is_file()):
        raise FelixError("Run on the prepared Ubuntu 24.04 host as root.")
    os.umask(0o077)
    import fcntl

    if args.command == "service-gate":
        verify_identity()
        service_gate()
        return
    with (BASE / "lock").open("a") as lock:
        if getattr(args, "lock_held", False):
            # The shell entrypoint passes FD 9. Never trust a flag to skip locking.
            shell_lock = os.fstat(9)
            cli_lock = os.fstat(lock.fileno())
            if (shell_lock.st_dev, shell_lock.st_ino) != (cli_lock.st_dev, cli_lock.st_ino):
                raise FelixError("Invalid inherited FelixProxy lock.")
            fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            fcntl.flock(lock, fcntl.LOCK_EX)
        verify_identity()
        handle(args)


if __name__ == "__main__":
    try:
        main()
    except FelixError as error:
        sys.exit(str(error))
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.SubprocessError):
        sys.exit("Operation failed. Inspect the service status and private state.")
