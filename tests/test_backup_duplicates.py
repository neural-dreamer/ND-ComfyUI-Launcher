"""Deterministic contention, accounting, restore and failure tests for shared objects."""
import hashlib
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import nd_backup as B


class DuplicateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "portable"
        self.store = Path(tmp.name) / "backups"
        self.user = self.root / "ComfyUI/user/default/workflows"
        self.user.mkdir(parents=True)
        self.files = {}

    def write(self, name, data):
        path = self.user / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.files[path.relative_to(self.root).as_posix()] = data

    def objects(self):
        return [p for p in (self.store/"objects").rglob("*") if p.is_file() and p.parent.name != "tmp"]

    def clean(self):
        self.assertFalse(list((self.store/"objects/tmp").iterdir()))
        self.assertFalse(list((self.store/"points").glob("*.tmp")))
        self.assertEqual(len(B._object_locks), 0)

    def restored(self, point, suffix="copy"):
        target = self.root.parent / suffix
        result = B.restore(target, self.store, point["id"])
        self.assertFalse(result["errors"])
        actual = {p.relative_to(target).as_posix():p.read_bytes() for p in target.rglob("*") if p.is_file()}
        self.assertEqual(actual, self.files)

    def concurrent(self, names, payload):
        # All workers have streamed the whole source before any worker can publish it.
        barrier = threading.Barrier(len(names), timeout=10)
        for name in names:
            self.write(name, payload)
        chunks, replace = B._file_chunks, os.replace
        publications = []

        def read(path):
            yield from chunks(path)
            barrier.wait()

        def record(src, dst):
            if Path(src).parent.name == "tmp":
                publications.append(dst)
            return replace(src, dst)

        with patch.object(B, "WORKERS", len(names)), patch.object(B, "_file_chunks", read), \
                patch.object(B.os, "replace", record):
            point = B.create(self.root, self.store)
        self.assertTrue(B.complete(point), point["errors"])
        self.assertEqual(len(publications), 1)
        self.assertEqual(self.objects(), publications)
        files = B.load_point(self.store,point["id"])["files"]["user"]
        self.assertEqual(set(files), set(self.files))
        self.assertEqual({v[0] for v in files.values()}, {hashlib.sha256(payload).hexdigest()})
        st = point["stats"]
        self.assertEqual((st["files"], st["new_files"]), (len(names), 1))
        self.assertEqual((st["bytes"], st["new_bytes"]), (len(names)*len(payload), len(payload)))
        self.assertEqual(st["stored_bytes"], publications[0].stat().st_size)
        self.assertEqual(st["disk_bytes"], st["stored_bytes"])
        self.clean()
        self.restored(point)

    def test_original_duplicate_json(self):
        self.concurrent(["02 By name.json","03 Ambiguous.json"], b'{"nodes": []}')

    def test_empty_raw_is_new_even_at_zero_bytes(self):
        self.concurrent(["zero.zip", "sub/zero.gz", "copy.png", "x.jpg"], b"")

    def test_empty_compressed(self):
        self.concurrent(["a.json","b.json","c.py","d.py"], b"")

    def test_mixed_extensions_same_object(self):
        self.concurrent(["a.json","nested/b.zip","c.png","Копия.py"], b"abc" * 20000)

    def test_parallel_unrelated_digests(self):
        self.write("a.json",b"v1")
        self.write("b.json",b"v2")
        barrier = threading.Barrier(2,timeout=5)
        replace = os.replace
        def together(src, dst):
            if Path(src).parent.name=="tmp":
                barrier.wait()
            return replace(src,dst)
        with patch.object(B.os,"replace",together), patch.object(B,"WORKERS",2):
            point = B.create(self.root,self.store)
        self.assertTrue(B.complete(point))
        self.assertEqual(point["stats"]["new_files"],2)
        self.clean()

    def test_recompression_and_new_duplicate(self):
        data = b"common" * 8000
        for name in ("first.json", "second.py", "third.zip"):
            self.write(name,data)
        with patch.object(B,"_compressible",return_value=False):
            old = B.create(self.root,self.store)
        self.assertEqual(len(self.objects()),1)
        self.assertFalse(self.objects()[0].suffix)
        self.write("new.png",data)
        same, chunks = B._same, B._file_chunks
        gate = threading.Barrier(4,timeout=8)
        def cached(*args):
            result = same(*args)
            gate.wait()
            return result
        def fresh(path):
            yield from chunks(path)
            if path.name=="new.png":
                gate.wait()
        with patch.object(B,"_same",cached), patch.object(B,"_file_chunks",fresh), patch.object(B,"WORKERS",4):
            new = B.create(self.root,self.store)
        self.assertTrue(B.complete(new),new["errors"])
        self.assertEqual((new["stats"]["new_files"],new["stats"]["stored_bytes"]), (0,0))
        self.assertEqual([p.suffix for p in self.objects()],[".z"])
        self.assertEqual(new["stats"]["disk_bytes"],self.objects()[0].stat().st_size)
        self.clean()
        self.restored(new)
        self.files.pop("ComfyUI/user/default/workflows/new.png")
        self.restored(old,"old")

    def test_keep_one_with_shared_content_and_new_paths(self):
        self.write("one.json",b"same")
        self.write("two.json",b"same")
        first=B.create(self.root,self.store,keep=1)
        self.write("three.json",b"same")
        second=B.create(self.root,self.store,keep=1)
        self.assertFalse((self.store/"points"/(first["id"]+".json.gz")).exists())
        self.assertEqual(second["stats"]["new_files"],0)
        self.assertEqual(len(self.objects()),1)
        self.restored(second)
        self.clean()

    def test_corrupt_shared_object_blocks_pruning(self):
        self.write("one.json",b"good")
        self.write("two.json",b"good")
        first=B.create(self.root,self.store,keep=1)
        obj=self.objects()[0]
        obj.write_bytes(b"damaged")
        self.write("another.json",b"good")
        bad=B.create(self.root,self.store,keep=1)
        self.assertFalse(B.complete(bad))
        self.assertEqual(bad["stats"]["errors"],3)
        self.assertEqual(obj.read_bytes(),b"damaged")
        self.assertIn(first["id"],[p["id"] for p in B.list_points(self.store)])
        with self.assertRaisesRegex(B.BackupError,"partial"):
            B.restore(self.root,self.store,bad["id"])
        self.clean()

    def test_failed_publish_is_not_reuse(self):
        self.write("old.json",b"safe")
        old=B.create(self.root,self.store,keep=1)
        self.write("a.json",b"dup")
        self.write("b.json",b"dup")
        replace=os.replace
        def deny(src,dst):
            if Path(src).parent.name=="tmp":
                raise PermissionError("test")
            return replace(src,dst)
        with patch.object(B.os,"replace",deny):
            result=B.create(self.root,self.store,keep=1)
        self.assertFalse(B.complete(result))
        self.assertEqual(result["stats"]["errors"],2)
        self.assertIn(old["id"],[p["id"] for p in B.list_points(self.store)])
        self.clean()
        self.files={k:v for k,v in self.files.items() if v==b"safe"}
        self.restored(old)

    def test_cancel_during_staging_keeps_previous(self):
        self.write("a.json",b"base")
        first=B.create(self.root,self.store)
        self.write("b.json",b"change")
        flag = threading.Event()
        chunks=B._file_chunks
        def cancel(path):
            yield from chunks(path)
            flag.set()
        with patch.object(B,"_file_chunks",cancel), self.assertRaises(B.Cancelled):
            B.create(self.root,self.store,cancel=flag.is_set,keep=1)
        self.assertEqual([pt["id"] for pt in B.list_points(self.store)],[first["id"]])
        self.clean()

    def test_read_error_and_failed_manifest_cleanup(self):
        self.write("bad.py",b"x")
        def failed(path):
            yield b"x"
            raise PermissionError("unreadable")
        with patch.object(B,"_file_chunks",failed):
            point=B.create(self.root,self.store)
        self.assertFalse(B.complete(point))
        self.clean()
        with patch.object(B.json,"dump",side_effect=OSError("full")), self.assertRaises(OSError):
            B.create(self.root,self.store)
        self.clean()
