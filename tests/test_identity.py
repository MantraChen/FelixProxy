from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import identity


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.account = SimpleNamespace(pw_uid=998, pw_gid=997, pw_dir="/nonexistent", pw_shell="/usr/sbin/nologin")
        self.group = SimpleNamespace(gr_gid=997, gr_mem=[])
        self.record = {"uid": 998, "gid": 997}
        self.inputs = dict(groups=[997], password="!", limits=(999, 999),
                           uid_names={"felixproxy"}, gid_names={"felixproxy"})

    def test_verified_system_identity(self):
        identity.verify_account(self.account, self.group, self.record, **self.inputs)

    def test_unlocked_shared_or_privileged_identity_fails_closed(self):
        for options in ({"groups": [997, 27, 4]}, {"password": "not-locked"},
                        {"uid_names": {"felixproxy", "other"}}, {"gid_names": {"alias"}},
                        {"limits": (950, 950)}):
            with self.subTest(options=options), self.assertRaises(identity.FelixError):
                identity.verify_account(self.account, self.group, self.record, **(self.inputs | options))
        for attr, value in (("pw_shell", "/bin/bash"), ("pw_dir", "/home/felixproxy"), ("pw_uid", 0)):
            with self.subTest(attr=attr), self.assertRaises(identity.FelixError):
                account = SimpleNamespace(**(vars(self.account) | {attr: value}))
                identity.verify_account(account, self.group, self.record, **self.inputs)
        with self.assertRaises(identity.FelixError):
            identity.verify_account(self.account, self.group, {"uid": 999, "gid": 997}, **self.inputs)

    def test_process_must_be_in_service_cgroup(self):
        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp)
            pid = proc / "101"
            pid.mkdir()
            (pid / "status").write_text("Uid:\t998\t998\t998\t998\n")
            (pid / "cgroup").write_text("0::/system.slice/felixproxy.service\n")
            identity.verify_processes(998, proc)
            (pid / "cgroup").write_text("0::/user.slice/unrelated.scope\n")
            with self.assertRaises(identity.FelixError):
                identity.verify_processes(998, proc)

    def test_direct_sudo_policy_must_report_explicit_denial(self):
        denied = SimpleNamespace(returncode=0, stdout="User felixproxy is not allowed to run sudo on lab.\n", stderr="")
        allowed = SimpleNamespace(returncode=0, stdout="User felixproxy may run commands on lab.\n", stderr="")
        unknown = SimpleNamespace(returncode=1, stdout="", stderr="")
        with patch.object(Path, "is_file", return_value=True), patch.object(
                identity.subprocess, "run", side_effect=[denied, allowed, unknown]):
            identity.verify_sudo_policy()
            with self.assertRaises(identity.FelixError):
                identity.verify_sudo_policy()
            with self.assertRaises(identity.FelixError):
                identity.verify_sudo_policy()
