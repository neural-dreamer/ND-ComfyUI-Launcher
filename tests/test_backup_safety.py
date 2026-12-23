"""Recovery and retention invariants on disposable stores."""
import errno
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nd_backup as B


class SafetyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "build"
        self.store = Path(tmp.name) / "store"
        self.main = self.root / "ComfyUI/main.py"
        self.main.parent.mkdir(parents=True)
        self.main.write_bytes(b"old")
        self.node = self.root / "ComfyUI/custom_nodes/A/node.py"
        self.node.parent.mkdir(parents=True)
        self.node.write_bytes(b"stable")
        self.old = self.create()["id"]
        self.main.write_bytes(b"live")
        self.extra = self.main.with_name("extra.py")
        self.extra.write_bytes(b"extra")

    def create(self, keep=1, **kw):
        return B.create(self.root, self.store, keep=keep, **kw)

    def ids(self):
        return [p["id"] for p in B.list_points(self.store, self.root)]

    def restore(self, **kw):
        return B.restore(self.root, self.store, self.old, **kw)

    def unchanged(self):
        self.assertEqual(self.main.read_bytes(), b"live")
        self.assertEqual(self.extra.read_bytes(), b"extra")
        self.assertIn(self.old, self.ids())

    def test_save_first_and_next_cleanup(self):
        result = self.restore(save_first=True, keep=1)
        self.assertTrue(result["deferred"])
        self.assertEqual(self.ids(), [result["safety"]["id"], self.old])
        self.assertEqual(self.main.read_bytes(), b"old")
        B.restore(self.root, self.store, result["safety"]["id"])
        self.unchanged()
        new = self.create(expected_prune=self.ids())
        self.assertEqual(self.ids(), [new["id"]])

    def test_defer_when_preview_is_stale(self):
        self.create(keep=0)
        result = self.create(expected_prune=(self.old,))
        self.assertTrue(result["cleanup_deferred"])
        self.assertEqual(len(self.ids()), 3)
        B.prune(self.store, self.root, 0)
        self.assertEqual(len(self.ids()), 3)

    def test_partial_not_counted(self):
        with patch.object(B, "_store_file", side_effect=PermissionError("test")):
            part = self.create()
        self.assertFalse(B.complete(part))
        with self.assertRaises(B.BackupError):
            B.restore(self.root, self.store, part["id"])
        self.unchanged()
        full = self.create()
        self.assertEqual(self.ids(), [full["id"], part["id"]])

    def test_incomplete_safety_stops_restore(self):
        with patch.object(B, "_store_file", side_effect=OSError(errno.ENOSPC, "disk full")):
            with self.assertRaisesRegex(B.BackupError, "partial"):
                self.restore(save_first=True)
        self.unchanged()
        self.assertFalse((self.store / "trash").exists())

    def test_traversal_error_not_empty_area(self):
        walk = os.walk

        def denied(base, **kwargs):
            if Path(base).name == "custom_nodes":
                kwargs["onerror"](PermissionError(str(base)))
                return []
            return walk(base, **kwargs)
        with patch.object(os, "walk", side_effect=denied):
            self.assertFalse(B.complete(self.create()))
            with self.assertRaises(PermissionError):
                self.restore()
        self.unchanged()

    def test_no_cleanup_on_manifest_write_failure(self):
        with patch.object(B, "_write_json", side_effect=OSError(errno.ENOSPC, "no space")):
            with self.assertRaises(OSError):
                self.create()
        self.assertEqual(self.ids(), [self.old])
        self.unchanged()

    def test_corrupt_cache_and_bad_last_object(self):
        point = B.load_point(self.store, self.old)
        sha = next(iter(point["files"]["nodes"].values()))[0]
        obj = B._obj(self.store, sha)
        obj.write_bytes(obj.read_bytes()[:-1])
        self.assertTrue(self.restore()["damaged"])
        self.assertFalse(B.complete(self.create()))
        self.unchanged()
        self.assertFalse((self.store / "trash").exists())
        self.restore(areas=("comfy",))
        self.assertEqual(self.main.read_bytes(), b"old")

    def test_same_mtime_and_size_not_trusted(self):
        ts = self.node.stat().st_mtime_ns
        self.node.write_bytes(b"change")
        os.utime(self.node, ns=(ts, ts))
        point = self.create(keep=0)
        self.restore()
        self.assertEqual(self.node.read_bytes(), b"stable")
        B.restore(self.root, self.store, point["id"])
        self.assertEqual(self.node.read_bytes(), b"change")

    def test_missing_object_stops_before_safety(self):
        sha = next(iter(B.load_point(self.store, self.old)["files"]["nodes"].values()))[0]
        B._obj(self.store, sha).unlink()
        with self.assertRaisesRegex(B.BackupError, "missing"):
            self.restore(save_first=True)
        self.assertEqual(self.ids(), [self.old])
        self.unchanged()

    def test_invalid_manifest_blocks_gc(self):
        orphan = self.store / "objects/ff" / ("f" * 64)
        orphan.parent.mkdir(exist_ok=True)
        orphan.write_bytes(b"keep")
        (self.store / "points/bad.json.gz").write_bytes(b"truncated")
        self.assertEqual(B.gc(self.store), 0)
        self.assertTrue(self.create()["cleanup_deferred"])
        self.assertTrue(orphan.exists())
        self.unchanged()

    def test_cancel_at_summary(self):
        cancelled = []
        with self.assertRaises(B.Cancelled):
            self.create(progress=lambda _, text: cancelled.append(1) if text == "summary" else None,
                        cancel=lambda: bool(cancelled))
        self.unchanged()
        self.assertEqual(self.ids(), [self.old])

    def test_stage_out_of_space(self):
        with patch.object(B.shutil, "copy2", side_effect=OSError(errno.ENOSPC, "disk full")):
            with self.assertRaises(OSError):
                self.restore()
        self.unchanged()

    def test_undo_after_replacement_error_and_cancellation(self):
        original = os.replace
        for mode in ("cancel", "error"):
            cancelled = []

            def fault(src, dst):
                if Path(src) == self.extra and mode == "error":
                    raise PermissionError(str(src))
                original(src, dst)
                if Path(dst) == self.main:
                    cancelled.append(mode == "cancel")
            with patch.object(os, "replace", side_effect=fault):
                with self.assertRaises(B.Cancelled if mode == "cancel" else PermissionError):
                    self.restore(cancel=lambda: any(cancelled))
            self.unchanged()
            self.assertFalse((self.root / ".nd-restore-pending").exists())

    def test_reject_wrong_build_and_ambiguous_manifest(self):
        with self.assertRaises(B.BackupError):
            B.restore(self.root.parent / "other", self.store, self.old, own_build=True)
        point = B.load_point(self.store, self.old)
        del point["files"]["nodes"]
        B._write_json(self.store / "points" / (self.old + ".json.gz"), point, True)
        with self.assertRaises(B.BackupError):
            self.restore()
        self.unchanged()

    def test_unavailable_lock(self):
        with patch.object(Path, "open", side_effect=PermissionError("unavailable")):
            with self.assertRaisesRegex(B.BackupError, "lock"):
                self.create()
        self.unchanged()

    def test_process_lock_and_crash(self):
        code = ("import nd_backup as b,sys,os\n"
                "with b.store_lock(sys.argv[1]):\n"
                " print('locked',flush=True)\n"
                " sys.stdin.readline()\n"
                " os._exit(19)")
        with subprocess.Popen([sys.executable, "-B", "-c", code, str(self.store)],
                              cwd=Path(B.__file__).parent, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as child:
            try:
                self.assertEqual(child.stdout.readline().strip(), "locked")
                for action in (self.create, self.restore, lambda: B.gc(self.store),
                               lambda: B.delete_point(self.store, self.old),
                               lambda: B.prune(self.store, self.root, 1)):
                    with self.assertRaisesRegex(B.BackupError, "lock"):
                        action()
            finally:
                child.communicate("\n", timeout=10)
        self.assertEqual(child.returncode, 19)
        self.unchanged()
        self.assertTrue(B.complete(self.create(keep=0)))
