"""Prove readiness with the pinned Hysteria client's authenticated handshake."""
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
import tempfile
from threading import Thread
import time

import yaml


class ProbeError(Exception):
    pass


def owns_server_socket(pid):
    sockets = subprocess.run(["ss", "-H", "-lunp", "sport = :443"], check=True,
                             capture_output=True, text=True, timeout=3)
    return f"pid={pid}," in sockets.stdout


def handshake(binary, path, peer, timeout, run_as=None):
    base_env = ({"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"}
                if run_as is not None else os.environ)
    env = {**base_env, "HYSTERIA_LOG_FORMAT": "json", "HYSTERIA_LOG_LEVEL": "info"}
    identity = {} if run_as is None else {"user": run_as[0], "group": run_as[1], "extra_groups": []}
    with subprocess.Popen([binary, "client", "--config", path, "--disable-update-check"],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, env=env, **identity) as child:
        events = Queue()

        def read_events():
            for line in child.stdout:
                try:
                    event = json.loads(line)
                except (UnicodeError, ValueError):
                    continue
                if isinstance(event, dict) and event.get("msg") == "connected to server":
                    events.put(event.get("addr"))
            events.put(None)

        reader = Thread(target=read_events, daemon=True)
        reader.start()
        try:
            # v2.14.0 emits this event only after QUIC/TLS and the auth exchange succeed.
            return events.get(timeout=timeout) == peer
        except Empty:
            return False
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)
            reader.join(timeout=2)


def check(binary, domain, name, password, *, peer="127.0.0.1:443", timeout=105, owner=None, ca=None, run_as=None):
    tls = {"sni": domain, "insecure": False}
    if ca is not None:
        tls["ca"] = str(ca)  # Used by isolated tests. Production trusts the OS CA store.
    config = {"server": peer, "auth": f"{name}:{password}", "tls": tls,
              "lazy": False, "socks5": {"listen": "127.0.0.1:0"}}
    deadline = time.monotonic() + timeout
    with tempfile.TemporaryDirectory(prefix="felixproxy-probe-") as private:
        path = Path(private) / "client.json"
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w",
                       encoding="utf-8") as output:
            json.dump(config, output)
        if run_as is not None:
            os.chown(path, *run_as)
            os.chown(private, *run_as)
        while (remaining := deadline - time.monotonic()) > 0:
            if owner is None or owner():
                if handshake(binary, path, peer, min(remaining, 6), run_as) and (owner is None or owner()):
                    return
            time.sleep(min(max(0, deadline - time.monotonic()), 0.25))
    raise ProbeError("QUIC/TLS/userpass readiness timed out or failed. Check certificate issuance, SNI and UDP 443.")


def check_config(path, binary, pid, timeout):
    import pwd

    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    domain, = config["acme"]["domains"]
    name, password = next(iter(config["auth"]["userpass"].items()))
    service = pwd.getpwnam("felixproxy")
    check(binary, domain, name, password, timeout=timeout,
          owner=lambda: owns_server_socket(pid), run_as=(service.pw_uid, service.pw_gid))


if __name__ == "__main__":
    try:
        if len(sys.argv) != 3 or not sys.argv[2].isdecimal():
            raise ProbeError("systemd did not pass the Hysteria main PID to the readiness probe.")
        config_path, pid = sys.argv[1:]
        if int(pid) <= 0:
            raise ProbeError("Hysteria main process is missing.")
        check_config(Path(config_path), Path(__file__).with_name("hysteria"), int(pid), 105)
        print("FelixProxy ready: verified TLS and userpass over loopback QUIC.")
    except ProbeError as error:
        sys.exit(str(error))
    except OSError as error:
        sys.exit(f"FelixProxy readiness I/O failed (errno {error.errno}). Check the credential and loopback setup.")
    except subprocess.SubprocessError:
        sys.exit("FelixProxy readiness socket monitoring failed.")
    except (ValueError, KeyError, StopIteration, TypeError, yaml.YAMLError):
        sys.exit("FelixProxy readiness credential does not contain a valid server configuration.")
