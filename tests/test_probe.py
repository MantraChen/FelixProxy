import contextlib
import datetime
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
import probe
import manage

HYSTERIA = os.environ.get("FELIX_TEST_HYSTERIA")
DOMAIN = "probe.example.org"


class ProbeTests(unittest.TestCase):
    def test_systemd_start_timeout_has_an_explicit_diagnostic(self):
        timeout = subprocess.TimeoutExpired(["systemctl", "start", "felixproxy.service"], 135)
        with patch.object(manage, "run", side_effect=timeout):
            with self.assertRaisesRegex(manage.FelixError, "systemd start timed out"):
                manage.systemctl("start")

    def test_bound_socket_without_verified_handshake_is_not_ready(self):
        with patch.object(probe, "handshake", return_value=False) as handshake:
            with self.assertRaisesRegex(probe.ProbeError, "QUIC/TLS/userpass"):
                probe.check("dummy", DOMAIN, "probe", "fixture", owner=lambda: True, timeout=.04)
        handshake.assert_called()

    def test_socket_owner_must_still_match_after_handshake(self):
        owners = iter((True, False))
        with patch.object(probe, "handshake", return_value=True):
            with self.assertRaises(probe.ProbeError):
                probe.check("dummy", DOMAIN, "probe", "fixture", owner=lambda: next(owners, False), timeout=.04)

    def test_handshake_uses_minimal_env_when_dropping_privileges(self):
        import io
        import json

        captured = {}

        class DummyChild:
            stdout = io.BytesIO((json.dumps({"msg": "connected to server", "addr": "127.0.0.1:443"}) + "\n").encode())
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def poll(self): return 0
            def kill(self): pass
            def wait(self, timeout=None): return 0

        def fake_popen(cmd, **kwargs):
            captured.update(kwargs)
            return DummyChild()

        with (patch.dict(os.environ, {"CF_API_TOKEN": "should-not-leak"}),
              patch.object(probe.subprocess, "Popen", side_effect=fake_popen)):
            self.assertTrue(probe.handshake("hysteria", "/tmp/c.json", "127.0.0.1:443", 2, run_as=(997, 997)))
        self.assertNotIn("CF_API_TOKEN", captured["env"])
        self.assertEqual(set(captured["env"]), {"PATH", "HYSTERIA_LOG_FORMAT", "HYSTERIA_LOG_LEVEL"})
        self.assertEqual(captured["user"], 997)
        self.assertEqual(captured["group"], 997)
        self.assertEqual(captured["extra_groups"], [])


def certificate(directory):
    cert = directory / "cert.pem"
    key = directory / "key.pem"
    if shutil.which("openssl"):
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", f"/CN={DOMAIN}", "-addext", f"subjectAltName=DNS:{DOMAIN}",
                        "-out", cert, "-keyout", key], check=True, capture_output=True)
    else:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, DOMAIN)])
        now = datetime.datetime.now(datetime.timezone.utc)
        signed = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                  .public_key(private.public_key()).serial_number(x509.random_serial_number())
                  .not_valid_before(now - datetime.timedelta(minutes=1))
                  .not_valid_after(now + datetime.timedelta(days=1))
                  .add_extension(x509.SubjectAlternativeName([x509.DNSName(DOMAIN)]), False)
                  .sign(private, hashes.SHA256()))
        cert.write_bytes(signed.public_bytes(serialization.Encoding.PEM))
        key.write_bytes(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                             serialization.NoEncryption()))
    return cert, key


@contextlib.contextmanager
def server(path):
    with subprocess.Popen([HYSTERIA, "server", "-c", path, "--disable-update-check"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as child:
        try:
            yield child
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)


@unittest.skipUnless(HYSTERIA, "Set FELIX_TEST_HYSTERIA to the pinned native binary.")
class NativeProbeTests(unittest.TestCase):
    def test_tls_identity_trust_missing_certificate_and_revocation(self):
        import json

        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            cert, key = certificate(directory)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as reservation:
                reservation.bind(("127.0.0.1", 0))
                peer = f"127.0.0.1:{reservation.getsockname()[1]}"
            config = {"listen": peer, "tls": {"cert": str(cert), "key": str(key)},
                      "auth": {"type": "userpass", "userpass": {"member": "old-fixture", "control": "other-fixture"}}}
            path = directory / "server.json"
            path.write_text(json.dumps(config))
            with server(path):
                probe.check(HYSTERIA, DOMAIN, "member", "old-fixture", ca=cert, peer=peer, timeout=5)
                for domain, trust in ((DOMAIN, None), ("wrong.example.org", cert)):
                    with self.subTest(domain=domain, trusted=trust is not None), self.assertRaises(probe.ProbeError):
                        probe.check(HYSTERIA, domain, "member", "old-fixture", ca=trust, peer=peer, timeout=1.5)
            del config["auth"]["userpass"]["member"]
            path.write_text(json.dumps(config))
            with server(path):
                probe.check(HYSTERIA, DOMAIN, "control", "other-fixture", ca=cert, peer=peer, timeout=5)
                with self.assertRaises(probe.ProbeError):
                    probe.check(HYSTERIA, DOMAIN, "member", "old-fixture", ca=cert, peer=peer, timeout=1.5)
            config["tls"]["cert"] = str(directory / "missing.pem")
            path.write_text(json.dumps(config))
            with server(path) as child:
                self.assertNotEqual(child.wait(timeout=5), 0)
                with self.assertRaises(probe.ProbeError):
                    probe.check(HYSTERIA, DOMAIN, "control", "other-fixture", ca=cert, peer=peer, timeout=1)

    def test_occupied_udp_port_cannot_start_server(self):
        import json

        with tempfile.TemporaryDirectory() as temp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as port:
            if sys.platform == "win32":
                port.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            port.bind(("127.0.0.1", 0))
            root = Path(temp)
            cert, key = certificate(root)
            path = root / "server.json"
            path.write_text(json.dumps({"listen": f"127.0.0.1:{port.getsockname()[1]}",
                                        "tls": {"cert": str(cert), "key": str(key)},
                                        "auth": {"type": "userpass", "userpass": {"member": "fixture"}}}))
            with server(path) as child:
                self.assertNotEqual(child.wait(timeout=5), 0)
