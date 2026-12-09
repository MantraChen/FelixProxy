import argparse
import contextlib
import datetime
import io
import os
from pathlib import Path
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "server"), str(ROOT / "scripts")]
import manage
import accounts
import update_dns

OPTIONS = {"NODE_DOMAIN": accounts.DEFAULT_DOMAIN, "ACME_EMAIL": "contact@example.org"}
HYSTERIA = os.getenv("FELIX_TEST_HYSTERIA")


class ConfigTests(unittest.TestCase):
    def test_default_domain_matches_certificate_and_client(self):
        expected = "jp01.example.net"
        users = {"fixture": {"enabled": True, "password": "a" * 43}}
        self.assertEqual(accounts.settings(ROOT / ".env.example")["NODE_DOMAIN"], expected)
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            output = Path(directory)
            env = output / "settings.conf"
            env.write_text("ACME_EMAIL=contact@example.org\n", encoding="utf-8")
            options = manage.install_options(env)
            self.assertEqual(options["NODE_DOMAIN"], expected)
            server, _, _ = manage.server_config(users, options)
            self.assertEqual(yaml.safe_load(server)["acme"]["domains"], [expected])
            template = (ROOT / "client/mihomo-template.yaml").read_text(encoding="utf-8")
            accounts.profiles(users, options["NODE_DOMAIN"], template, output, "fixture")
            node = yaml.safe_load((output / "felix-fixture.yaml").read_text(encoding="utf-8"))["proxies"][0]
            self.assertEqual(node["server"], expected)
            self.assertEqual(node["sni"], expected)

    def test_dynamic_accounts_and_yaml(self):
        users = {f"member-{i}": accounts.new_account() for i in range(12)}
        revoked = users["member-2"]["password"]
        manage.mutate(users, "disable", "member-2")
        manage.mutate(users, "delete", "member-3")
        config, model, enabled = manage.server_config(users, OPTIONS)
        self.assertTrue(enabled)
        self.assertEqual(yaml.safe_load(config), model)
        self.assertEqual(len(model["auth"]["userpass"]), 10)
        self.assertNotIn(revoked, config)
        self.assertNotIn("{{", config)
        users = {name: {**value, "enabled": False} for name, value in users.items()}
        self.assertFalse(manage.server_config(users, OPTIONS)[2])

    def test_password_rotation_and_selective_profile(self):
        users = {user: accounts.new_account() for user in ("alice", "bob")}
        old = users["alice"]["password"]
        other = users["bob"]["password"]
        manage.mutate(users, "reset-password", "alice")
        self.assertNotEqual(old, users["alice"]["password"])
        self.assertEqual(other, users["bob"]["password"])
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            output = Path(tmp)
            template = (ROOT / "client/mihomo-template.yaml").read_text(encoding="utf-8")
            accounts.profiles(users, accounts.DEFAULT_DOMAIN, template, output, "alice")
            self.assertEqual([path.name for path in output.iterdir()], ["felix-alice.yaml"])
            content = (output / "felix-alice.yaml").read_text(encoding="utf-8")
            config = yaml.safe_load(content)
            self.assertNotIn("{{", content)
            self.assertNotIn(other, content)
            self.assertEqual(config["mode"], "rule")
            self.assertFalse(config["tun"]["enable"])
            self.assertFalse(config["proxies"][0]["skip-cert-verify"])
            self.assertEqual(config["proxies"][0]["password"], "alice:" + users["alice"]["password"])
            self.assertEqual(config["rules"][-1], "MATCH,PROXY")
            manage.mutate(users, "disable", "alice")
            with self.assertRaises(accounts.FelixError):
                accounts.profiles(users, accounts.DEFAULT_DOMAIN, template, output, "alice")

    def test_invalid_data_and_placeholders(self):
        with self.assertRaises(accounts.FelixError):
            accounts.username("Admin:inject")
        with self.assertRaises(accounts.FelixError):
            manage.server_config({}, {**OPTIONS, "NODE_DOMAIN": "localhost\nfoo"})
        with self.assertRaises(accounts.FelixError):
            accounts.render("unrecognized {{OTHER}}", DOMAIN="example.org")
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "users.json"
            db.write_text('{"schema":1,"users":{"alice":{},"alice":{}}}', encoding="utf-8")
            with self.assertRaises(accounts.FelixError):
                accounts.read_users(db)

    def test_dry_run_never_calls_provider(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            env = Path(directory) / ".env"
            env.write_text("DNS_PROVIDER=cloudflare\n", encoding="utf-8")
            args = argparse.Namespace(env=env, old_ip="192.0.2.1", new_ip="192.0.2.2", apply=False)
            with patch.object(update_dns, "cloudflare") as api:
                update_dns.update(args)
                api.assert_not_called()

    def test_restore_rejects_paths_and_links(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, kind in [("../outside", tarfile.REGTYPE), ("acme/hop", tarfile.SYMTYPE)]:
                archive = root / "test.tar.gz"
                with tarfile.open(archive, "w:gz") as writer:
                    entry = tarfile.TarInfo(name)
                    entry.type = kind
                    entry.linkname = "../../outside"
                    writer.addfile(entry)
                with self.assertRaises(accounts.FelixError):
                    manage.extract_backup(archive, root)

    def test_backup_archive_roundtrip(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            dest = root / "restore"
            dest.mkdir()
            acme = root / "acme"
            acme.mkdir()
            (acme / "state").write_bytes(b"test-only fixture")
            files = {name: source / name.replace("/", "-") for name in manage.archive_files()}
            for path in files.values():
                path.write_bytes(b"fixture")
            with (patch.object(manage, "archive_files", return_value=files),
                  patch.object(manage, "ACME", acme), patch.object(manage, "BASE", root),
                  patch.object(manage, "sync_dir"), contextlib.redirect_stdout(io.StringIO())):
                manage.backup()
                archive, = (root / "backups").iterdir()
                manage.extract_backup(archive, dest)
            self.assertEqual((dest / "acme/state").read_bytes(), b"test-only fixture")
            for name in files:
                self.assertEqual((dest / name).read_bytes(), b"fixture")

    def test_native_validation_failure_does_not_switch(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            with (patch.object(manage, "BASE", base),
                  patch.object(manage, "native_check", side_effect=accounts.FelixError("rejected")),
                  patch.object(manage, "switch") as switch):
                with self.assertRaisesRegex(accounts.FelixError, "rejected"):
                    manage.apply({"alice": accounts.new_account()}, OPTIONS)
                switch.assert_not_called()
                self.assertFalse((base / "pending").exists())

    def test_restart_failure_rolls_back_the_pointer(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()):
            base = Path(directory)
            current = base / "current"
            # Simulate filesystem link operations only. Exercise the real transaction and rollback.
            current.touch()
            saved = "generations/last-good"
            with (patch.object(manage, "BASE", base), patch.object(manage, "native_check"),
                  patch.object(manage, "sys"), patch.object(manage, "sync_dir"),
                  patch.object(Path, "is_symlink", return_value=True),
                  patch.object(manage.os, "readlink", return_value=saved),
                  patch.object(manage, "switch") as switch, patch.object(manage, "systemctl"),
                  patch.object(manage, "activate", side_effect=[accounts.FelixError("failed"), None]) as activate):
                with self.assertRaisesRegex(accounts.FelixError, "Previous state restored"):
                    manage.apply({"alice": accounts.new_account()}, OPTIONS)
                self.assertEqual(switch.call_args.args, (saved,))
                self.assertEqual(activate.call_args.args, (saved,))
                self.assertFalse((base / "pending").exists())

    def test_release_pin_validation_and_update_command(self):
        import hashlib
        from types import SimpleNamespace

        pin = manage.read_release_pin(ROOT / "server/hysteria.release")
        self.assertEqual(set(pin), {"version", "amd64", "arm64"})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for bad in (
                "version=2.14.0\namd64=short\narm64=" + "0" * 64 + "\n",
                "version=bad\namd64=" + "0" * 64 + "\narm64=" + "0" * 64 + "\n",
                "version=2.14.0\namd64=" + "0" * 64 + "\narm64=" + "0" * 64 + "\nextra=1\n",
            ):
                bad_pin = root / "bad.release"
                bad_pin.write_text(bad, encoding="utf-8")
                with self.assertRaises(accounts.FelixError):
                    manage.read_release_pin(bad_pin)

            current = root / "current"
            current.mkdir()
            users = {"alice": accounts.new_account()}
            (current / "users.json").write_text(accounts.dump_users(users), encoding="utf-8")
            (current / "settings.json").write_text('{"NODE_DOMAIN": "jp01.example.net", "ACME_EMAIL": "contact@example.org"}\n', encoding="utf-8")
            rendered, _, _ = manage.server_config(users, OPTIONS)
            (current / "config.yaml").write_text("stale: true\n", encoding="utf-8")
            binary = root / "hysteria"
            binary.write_bytes(b"binary-v1")
            digest = hashlib.sha256(b"binary-v1").hexdigest()
            pin_file = root / "hysteria.release"
            pin_file.write_text(f"version=2.14.0\namd64={digest}\narm64={digest}\n", encoding="utf-8")
            args = argparse.Namespace(command="update", binary=binary, pin=pin_file)
            uname = SimpleNamespace(machine="x86_64")

            with (patch.object(manage, "BASE", root), patch.object(manage, "PIN", pin_file),
                  patch.object(manage, "BINARY", binary), patch.object(manage.os, "uname", return_value=uname),
                  patch.object(manage, "recover"), patch.object(manage, "backup") as do_backup,
                  patch.object(manage, "apply") as do_apply, patch.object(manage, "healthcheck") as do_health):
                manage.handle(args)
                do_backup.assert_called_once()
                do_apply.assert_called_once_with(users, OPTIONS)
                do_health.assert_not_called()

            (current / "config.yaml").write_text(rendered, encoding="utf-8")
            with (patch.object(manage, "BASE", root), patch.object(manage, "PIN", pin_file),
                  patch.object(manage, "BINARY", binary), patch.object(manage.os, "uname", return_value=uname),
                  patch.object(manage, "recover"), patch.object(manage, "backup") as do_backup,
                  patch.object(manage, "apply") as do_apply, patch.object(manage, "healthcheck") as do_health):
                manage.handle(args)
                do_backup.assert_not_called()
                do_apply.assert_not_called()
                do_health.assert_called_once()

            new_binary = root / "hysteria.new"
            new_binary.write_bytes(b"binary-v2")
            new_digest = hashlib.sha256(b"binary-v2").hexdigest()
            new_pin = root / "hysteria.release.new"
            new_pin.write_text(f"version=2.15.0\namd64={new_digest}\narm64={new_digest}\n", encoding="utf-8")
            with (patch.object(manage, "BASE", root), patch.object(manage, "PIN", pin_file),
                  patch.object(manage, "BINARY", binary), patch.object(manage.os, "uname", return_value=uname),
                  patch.object(manage, "recover"), patch.object(manage, "backup") as do_backup,
                  patch.object(manage, "apply") as do_apply):
                manage.handle(argparse.Namespace(command="update", binary=new_binary, pin=new_pin))
                do_backup.assert_called_once()
                do_apply.assert_called_once_with(users, OPTIONS, binary=new_binary, pin=new_pin)

    def test_backup_retention_trims_oldest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            backups = root / "backups"
            backups.mkdir()
            created = []
            for index in range(manage.MAX_BACKUPS + 3):
                item = backups / f"felixproxy-20261209-0000{index:02d}-{index}.tar.gz"
                item.write_bytes(b"archive")
                os.utime(item, (1_700_000_000 + index, 1_700_000_000 + index))
                created.append(item.name)
            with patch.object(manage, "BASE", root), patch.object(manage, "sync_dir"):
                manage.trim_backups()
            remaining = sorted(path.name for path in backups.iterdir())
            self.assertEqual(remaining, sorted(created[-manage.MAX_BACKUPS:]))

    def test_server_config_includes_masquerade_bandwidth_and_acl(self):
        users = {"alice": accounts.new_account()}
        config, model, _ = manage.server_config(users, OPTIONS)
        self.assertEqual(model["bandwidth"], {"up": "200 mbps", "down": "100 mbps"})
        self.assertEqual(model["masquerade"]["type"], "proxy")
        self.assertTrue(model["masquerade"]["proxy"]["rewriteHost"])
        acl = model["acl"]["rules"][0]["match"]
        for expected in ("100.64.0.0/10", "224.0.0.0/4", "240.0.0.0/4", "64:ff9b::/96",
                         "ff00::/8", "metadata.google.internal", 'suffix("internal")'):
            self.assertIn(expected, acl)
        self.assertEqual(yaml.safe_load(config), model)

    def test_native_check_sanitizes_auth_and_drops_privileges(self):
        from types import SimpleNamespace

        users = {"alice": accounts.new_account()}
        secret = users["alice"]["password"]
        _, model, _ = manage.server_config(users, OPTIONS)
        captured = {}

        class DummyProcess:
            pid = 4321
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def poll(self): return None
            def terminate(self): pass
            def wait(self, timeout=None): return 0
            def kill(self): pass

        def fake_popen(cmd, **kwargs):
            captured["config"] = Path(cmd[3]).read_text(encoding="utf-8")
            captured["kwargs"] = kwargs
            return DummyProcess()

        fake_pwd = SimpleNamespace(getpwnam=lambda name: SimpleNamespace(pw_uid=997, pw_gid=997))
        with (patch.object(manage, "run"), patch.object(manage, "owns_udp", return_value=True),
              patch.object(manage.time, "sleep"), patch.object(manage.sys, "platform", "linux"),
              patch.object(manage.os, "geteuid", return_value=0, create=True),
              patch.object(manage.os, "chown") as chown,
              patch.dict(sys.modules, {"pwd": fake_pwd}),
              patch.object(manage.subprocess, "Popen", side_effect=fake_popen)):
            manage.native_check(model, Path("/usr/local/lib/felixproxy/hysteria"))
        self.assertNotIn(secret, captured["config"])
        self.assertEqual(captured["kwargs"]["user"], 997)
        self.assertEqual(captured["kwargs"]["group"], 997)
        self.assertEqual(captured["kwargs"]["extra_groups"], [])
        self.assertEqual(set(captured["kwargs"]["env"]), {"PATH"})
        self.assertEqual(chown.call_count, 4)


def free_port(kind):
    with socket.socket(socket.AF_INET, kind) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@contextlib.contextmanager
def process(mode, config):
    with subprocess.Popen([HYSTERIA, mode, "-c", config, "--disable-update-check"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as child:
        try:
            yield child
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=10)


@unittest.skipUnless(HYSTERIA, "Set FELIX_TEST_HYSTERIA for loopback authentication tests.")
class LoopbackTests(unittest.TestCase):
    def test_auth_rejection_and_independent_users(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            tls_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
            now = datetime.datetime.now(datetime.timezone.utc)
            cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                    .public_key(tls_key.public_key()).serial_number(x509.random_serial_number())
                    .not_valid_before(now - datetime.timedelta(minutes=1))
                    .not_valid_after(now + datetime.timedelta(days=1))
                    .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
                    .sign(tls_key, hashes.SHA256()))
            key_path = directory / "key.pem"
            accounts.write_private(key_path, tls_key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption()).decode())
            cert_path = directory / "cert.pem"
            accounts.write_private(cert_path, cert.public_bytes(serialization.Encoding.PEM).decode())
            server_path, client_path = directory / "server.yaml", directory / "client.yaml"
            users = {user: accounts.new_account() for user in ("alice", "bob")}
            alice = users["alice"]["password"]
            bob = users["bob"]["password"]
            server_port = free_port(socket.SOCK_DGRAM)

            def check(user, password, accepted):
                socks = free_port(socket.SOCK_STREAM)
                data = {"server": f"127.0.0.1:{server_port}", "auth": f"{user}:{password}",
                        "tls": {"sni": "localhost", "ca": str(cert_path), "insecure": False},
                        "socks5": {"listen": f"127.0.0.1:{socks}"}, "lazy": False}
                client_path.unlink(missing_ok=True)
                accounts.write_private(client_path, yaml.safe_dump(data))
                with process("client", client_path) as client:
                    deadline = time.monotonic() + 8
                    while client.poll() is None and time.monotonic() < deadline:
                        try:
                            with socket.create_connection(("127.0.0.1", socks), timeout=0.15):
                                self.assertTrue(accepted, "Revoked credentials were accepted")
                                return
                        except OSError:
                            time.sleep(0.1)
                    self.assertFalse(accepted, "Valid credentials failed to connect")
                    self.assertNotIn(client.poll(), (None, 0))

            for phase in ("initial", "disable", "reset", "delete"):
                if phase == "reset":
                    manage.mutate(users, "enable", "alice")
                    manage.mutate(users, "reset-password", "alice")
                elif phase != "initial":
                    manage.mutate(users, phase, "alice")
                _, config, _ = manage.server_config(users, OPTIONS)
                config.pop("acme")
                config["listen"] = f"127.0.0.1:{server_port}"
                config["tls"] = {"cert": str(cert_path), "key": str(key_path)}
                server_path.unlink(missing_ok=True)
                accounts.write_private(server_path, yaml.safe_dump(config))
                for target in ("169.254.169.254:80", "100.64.0.1:80", "metadata.google.internal:80"):
                    command = [HYSTERIA, "acl", "test", "-c", server_path, target]
                    output = subprocess.run(command, check=True, capture_output=True, text=True, timeout=5)
                    self.assertIn("Outbound:  reject", output.stdout)
                with process("server", server_path) as server:
                    time.sleep(0.5)
                    self.assertIsNone(server.poll())
                    check("bob", bob, True)
                    check("alice", alice, phase == "initial")
                    if phase == "reset":
                        check("alice", users["alice"]["password"], True)


if __name__ == "__main__":
    unittest.main()
