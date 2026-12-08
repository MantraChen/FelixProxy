import contextlib
import errno
import os
from pathlib import Path
import signal
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
import manage
from accounts import dump_users, new_account, read_users

OPTIONS = {"NODE_DOMAIN": "lab.example.org", "ACME_EMAIL": "admin@example.org"}


class StateRenderingTests(unittest.TestCase):
    def test_runtime_yaml_matches_after_database_key_order_changes(self):
        users = {"zeta": new_account(), "alpha": new_account()}
        original = manage.server_config(users, OPTIONS)[0]
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "users.json"
            database.write_text(dump_users(users), encoding="utf-8")
            reloaded = read_users(database)
        self.assertNotEqual(list(users), list(reloaded))
        self.assertEqual(original, manage.server_config(reloaded, OPTIONS)[0])


@unittest.skipUnless(sys.platform == "linux", "Uses real POSIX symlinks, fsync, fork and SIGKILL.")
class CrashTransactions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.runtime = self.base / "running"
        self.checkpoint = None
        self.active = contextlib.ExitStack()
        self.addCleanup(self.active.close)
        self.patch("BASE", self.base)
        self.patch("native_check", lambda *args: None)
        self.patch("service_requested", self.runtime.exists)
        self.patch("systemctl", self.systemctl)
        self.patch("activate", self.activate)
        self.old = {"old": new_account()}
        self.new = {"new": new_account()}
        manage.apply(self.old, OPTIONS)
        self.old_target = manage.current_target()

    def patch(self, name, value):
        self.active.enter_context(patch.object(manage, name, value))

    def systemctl(self, command):
        if command != "stop":
            raise AssertionError(f"Unexpected fake systemd command {command}")
        self.runtime.unlink(missing_ok=True)
        self.kill_at("old_stopped")

    def activate(self, target):
        if target and (self.base / target / "has-enabled-users").exists():
            manage.service_gate()
            self.runtime.write_text(target)
        else:
            self.runtime.unlink(missing_ok=True)
        self.kill_at("new_started")

    def kill_at(self, name):
        if self.checkpoint == name:
            os.kill(os.getpid(), signal.SIGKILL)

    def run_crashed(self, point):
        phase, rename, switch = manage.phase, manage.durable_rename, manage.switch

        def staged(record, name, **kwargs):
            phase(record, name, **kwargs)
            self.kill_at(name)

        def published(source, target):
            if target.name == "pending":
                self.kill_at("candidate_staged")
            rename(source, target)
            if target.name == "pending":
                self.kill_at("pending_published")
            if target.name.startswith("cleanup-state-"):
                self.kill_at("cleanup")

        def switched(target):
            switch(target)
            self.kill_at("pointer_replaced")

        pid = os.fork()
        if pid == 0:
            self.checkpoint = point
            self.patch("phase", staged)
            self.patch("durable_rename", published)
            self.patch("switch", switched)
            try:
                manage.apply(self.new, OPTIONS)
            finally:
                os._exit(101)
        _, status = os.waitpid(pid, 0)
        self.assertTrue(os.WIFSIGNALED(status))
        self.assertEqual(os.WTERMSIG(status), signal.SIGKILL)

    def check_crash(self, point, expected, boot_allowed):
        self.run_crashed(point)
        if self.runtime.exists():
            self.assertEqual(self.runtime.read_text(), manage.current_target())
        self.runtime.unlink(missing_ok=True)  # A reboot tears down the old process.
        with patch.object(manage, "process_identity", return_value=None):
            if boot_allowed:
                self.activate(manage.current_target())
            else:
                with self.assertRaisesRegex(manage.FelixError, "unfinished transaction"):
                    self.activate(manage.current_target())
                self.assertFalse(self.runtime.exists())
        manage.recover()
        self.assertEqual(set(read_users(self.base / "current/users.json")), {expected})
        self.assertEqual(self.runtime.read_text(), manage.current_target())

    def test_candidate_preparation_crash(self):
        self.check_crash("candidate_staged", "old", True)

    def test_pending_published_before_stop(self):
        self.check_crash("pending_published", "old", False)

    def test_stopped_before_pointer_change(self):
        self.check_crash("old_stopped", "old", False)

    def test_pointer_replaced_before_recording_switched(self):
        self.check_crash("pointer_replaced", "old", False)

    def test_before_candidate_start(self):
        self.check_crash("starting", "old", False)

    def test_candidate_started_before_commit(self):
        self.check_crash("new_started", "old", False)

    def test_after_durable_commit(self):
        self.check_crash("committed", "new", True)

    def test_after_retiring_commit_to_cleanup(self):
        self.check_crash("cleanup", "new", True)

    def test_cleanup_retry_never_rolls_back_commit(self):
        rename = manage.durable_rename

        def no_space(source, target):
            if target.name.startswith("cleanup-state-"):
                raise OSError(errno.ENOSPC, "synthetic cleanup fault")
            rename(source, target)

        with patch.object(manage, "durable_rename", side_effect=no_space):
            manage.apply(self.new, OPTIONS)
            self.assertEqual(manage.transaction(self.base / "pending")["phase"], "committed")
            self.assertEqual(set(read_users(self.base / "current/users.json")), {"new"})
            manage.recover()
        manage.recover()
        self.assertFalse((self.base / "pending").exists())
        self.assertEqual(set(read_users(self.base / "current/users.json")), {"new"})

    def test_intentional_stop_is_preserved_during_apply_and_rollback(self):
        self.runtime.unlink()
        self.run_crashed("pointer_replaced")
        manage.recover()
        self.assertFalse(self.runtime.exists())
        self.assertEqual(manage.current_target(), self.old_target)
        manage.apply(self.new, OPTIONS)
        self.assertFalse(self.runtime.exists())
        self.assertEqual(set(read_users(self.base / "current/users.json")), {"new"})

    def test_broken_record_stops_running_proxy(self):
        pending = self.base / "pending"
        pending.mkdir()
        (pending / "transaction.json").write_text('{"phase":"unknown"}')
        with self.assertRaises(manage.FelixError):
            manage.service_gate()
        with self.assertRaises(manage.FelixError):
            manage.recover()
        self.assertFalse(self.runtime.exists())
