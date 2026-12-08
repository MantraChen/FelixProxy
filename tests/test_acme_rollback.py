import errno
import io
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import manage


class AcmeRollbackTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.live = self.root / "live"
        self.stage = self.root / "stage"
        self.live.mkdir()
        self.stage.mkdir()
        (self.stage / "incoming").mkdir()
        (self.live / "old").write_text("old fixture")
        (self.stage / "incoming/new").write_text("new fixture")
        self.addCleanup(patch.stopall)
        patch.object(manage, "ACME", self.live).start()
        if sys.platform == "win32":
            patch.object(manage, "sync_dir").start()

    def test_existing_tree_is_restored_by_rename_with_metadata(self):
        before = (self.live / "old").stat()
        manage.switch_acme(self.stage)
        self.assertTrue((self.live / "new").is_file())
        manage.rollback_acme(self.stage, True)
        manage.rollback_acme(self.stage, True)
        after = (self.live / "old").stat()
        self.assertEqual(before.st_ino, after.st_ino)
        self.assertEqual(before.st_mode, after.st_mode)
        self.assertEqual(before.st_uid, after.st_uid)
        self.assertTrue((self.stage / "rejected/new").is_file())

    def test_links_are_never_dereferenced_during_rollback(self):
        external = self.root / "unrelated"
        external.write_text("unrelated synthetic fixture")
        try:
            (self.live / "internal-link").symlink_to("old")
            (self.live / "external-link").symlink_to(external)
        except OSError as error:
            self.skipTest(f"Host cannot create filesystem symlinks: {error.winerror if sys.platform == 'win32' else error.errno}")
        with patch.object(manage.shutil, "copytree", side_effect=AssertionError("unexpected traversal")):
            manage.switch_acme(self.stage)
            manage.rollback_acme(self.stage, True)
        self.assertEqual((self.live / "internal-link").readlink(), Path("old"))
        self.assertEqual((self.live / "external-link").readlink(), external)
        self.assertEqual({path.name for path in self.live.iterdir()}, {"old", "internal-link", "external-link"})

    def test_interrupted_switch_leaves_old_tree_available(self):
        rename = manage.durable_rename
        def interrupted(source, target):
            if source.name == "incoming":
                raise OSError(errno.EIO, "fixture interrupted")
            rename(source, target)
        with patch.object(manage, "durable_rename", side_effect=interrupted), self.assertRaises(OSError):
            manage.switch_acme(self.stage)
        self.assertTrue((self.stage / "previous/old").is_file())
        manage.rollback_acme(self.stage, True)
        self.assertTrue((self.live / "old").is_file())

    def test_enospc_during_rollback_preserves_old_tree(self):
        manage.switch_acme(self.stage)
        rename = manage.durable_rename
        def full(source, target):
            if source.name == "previous":
                raise OSError(errno.ENOSPC, "fixture no space")
            rename(source, target)
        with patch.object(manage, "durable_rename", side_effect=full), self.assertRaises(OSError):
            manage.rollback_acme(self.stage, True)
        self.assertTrue((self.stage / "previous/old").is_file())
        manage.rollback_acme(self.stage, True)
        self.assertTrue((self.live / "old").is_file())

    @unittest.skipUnless(sys.platform == "linux", "Linux descriptor-relative archive validation")
    def test_archive_rejects_links_and_special_files(self):
        import os
        plain = io.BytesIO()
        with tarfile.open(fileobj=plain, mode="w") as archive:
            manage.archive_acme(archive, self.live)
        plain.seek(0)
        with tarfile.open(fileobj=plain) as archive:
            self.assertTrue(archive.getmember("acme/old").isfile())
        (self.live / "ref").symlink_to(self.root / "synthetic-external")
        with tarfile.open(fileobj=io.BytesIO(), mode="w") as archive, self.assertRaises(manage.FelixError):
            manage.archive_acme(archive, self.live)
        (self.live / "ref").unlink()
        os.mkfifo(self.live / "fifo")
        with tarfile.open(fileobj=io.BytesIO(), mode="w") as archive, self.assertRaises(manage.FelixError):
            manage.archive_acme(archive, self.live)
