# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import nd_nodes as n
from nd_api import Snapshot
from nd_inspection import LocalState


def digest(folder):
    return {p.relative_to(folder): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file()}


class Nodes(unittest.TestCase):
    def test_only_untracked_python_cache_is_ignored(self):
        self.assertIsNone(n.local_changes(None))
        self.assertFalse(n.local_changes("?? a/__pycache__/b.cpython-313.opt-1.pyc\0"))
        for state in (" M __pycache__/b.cpython-313.pyc", "?? module.pyc",
                      "?? __pycache__/user.py", "?? __pycache__/file.txt",
                      "?? a/__pycache__/b.cpython-313.pyc\0?? edits.py"):
            self.assertTrue(n.local_changes(state))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cn = self.root / "ComfyUI/custom_nodes"
        self.p = self.cn / "MyNode"
        self.p.mkdir(parents=True)
        self.other = self.cn / "Other.disabled"
        self.other.mkdir()
        (self.other / "data").write_text("keep")
        self.site = self.root / "python_embeded/Lib/site-packages"
        (self.site/"torch-2.14.1+cu130.dist-info").mkdir(parents=True)
        (self.site/"torch.py").write_text("keep")
        (self.p/"__init__.py").write_text('NODE_CLASS_MAPPINGS = {"My Class": Node}')
        self.wf = self.root/"ComfyUI/user/default/workflows"
        self.wf.mkdir(parents=True)
        self.snap = Snapshot(None, "1", root=self.root, local=LocalState(imports=(("mynode","failed"),)))

    def row(self, git=None):
        return n.describe(self.root, self.p, git)

    def test_recovery(self):
        for path in self.p, self.other:
            before = digest(self.root)
            item = n.move_to_bin(self.root, n.describe(self.root, path))
            self.assertFalse(path.exists())
            self.assertEqual(item["enabled"], path == self.p)
            self.assertEqual(n.trash(self.root), ([item], 0))
            n.take(self.root, item)
            self.assertEqual(before, digest(self.root))

    def test_toggle(self):
        n.toggle(self.root,self.row())
        self.p = self.cn/"MyNode.disabled"
        n.toggle(self.root,self.row())
        self.assertTrue((self.cn/"MyNode").exists())

    def test_ambiguous(self):
        (self.cn/"MyNode.disabled").mkdir()
        with self.assertRaises(ValueError):
            n.move_to_bin(self.root,self.row())

    def test_identity(self):
        row = self.row()
        self.p.rename(self.cn/"changed")
        self.p.mkdir()
        with self.assertRaises(ValueError):
            n.move_to_bin(self.root,row)
        self.assertTrue(self.p.exists())

    def test_changed(self):
        row = self.row()
        (self.p/"added").touch()
        with self.assertRaises(ValueError):
            n.move_to_bin(self.root,row)

    def test_purge_selected_only(self):
        item = n.move_to_bin(self.root,self.row())
        before = digest(self.other), digest(self.site)
        n.take(self.root,item,True)
        self.assertEqual(n.trash(self.root),([],0))
        self.assertEqual(before,(digest(self.other),digest(self.site)))

    def test_invalid(self):
        for name in ("", "..", "../fake", "a/b", "a\\b", ".hidden", "aa.disabled.disabled", "NUL", "x:", "a."):
            self.assertFalse(n.valid(name), name)
        self.assertTrue(n.describe(self.root, self.site).error)

    def test_tamper(self):
        item = n.move_to_bin(self.root,self.row())
        (self.root/n.BIN/item["slot"]/"record.json").write_text(json.dumps(dict(item,original="../x")))
        self.assertEqual(n.trash(self.root),([],1))
        with self.assertRaises(ValueError):
            n.take(self.root,item,True)

    def test_conflict_and_space(self):
        item = n.move_to_bin(self.root,self.row())
        with patch.object(shutil,"disk_usage") as usage:
            usage.return_value.free = 0
            with self.assertRaises(ValueError):
                n.take(self.root,item)
        (self.cn/"MyNode.disabled").mkdir()
        with self.assertRaises(ValueError):
            n.take(self.root,item)
        self.assertEqual(n.trash(self.root), ([item], 0))

    def test_interrupt_before_after_rename(self):
        rename = Path.rename
        def interrupted(path, dst):
            rename(path,dst)
            raise InterruptedError()
        with patch.object(Path,"rename",side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                n.move_to_bin(self.root,self.row())
        self.assertTrue(self.p.exists())
        self.assertEqual(n.trash(self.root),([],0))
        with patch.object(Path,"rename",interrupted):
            with self.assertRaises(InterruptedError):
                n.move_to_bin(self.root,self.row())
        n.take(self.root,n.trash(self.root)[0][0])
        self.assertTrue(self.p.exists())

    def test_workflow_and_import(self):
        (self.wf/"deep.json").write_text(json.dumps(dict(nodes=[],definitions=dict(subgraphs=[dict(nodes=[dict(type="My Class")])]))))
        row = next(r for r in n.scan(self.snap,None)[0] if r.path == self.p)
        self.assertEqual(row.graphs,{"deep.json"})
        self.assertEqual(row.classes,{"My Class"})
        self.assertEqual(row.state,"failed")
        self.assertEqual(row.version,"")

    def test_dependencies(self):
        (self.p/"requirements.txt").write_text("torch>=2.12\nonnxruntime\ncv2; sys_platform=='other'\n-r another.txt\n")
        (self.other/"requirements.txt").write_text("torch<2.12")
        row, other = sorted(n.scan(self.snap,None)[0],key=lambda v:v.disabled)
        self.assertEqual(len(row.requirements),2)
        self.assertTrue(row.partial)
        self.assertEqual(row.requirements[0][2:4], ("ok",True))
        self.assertEqual(other.requirements[0][2:4], ("mismatch", True))
        self.assertEqual(len(row.requirements[0][-1]),2)
        self.assertEqual(row.requirements[1][2],"missing")

    def test_unknown_dist(self):
        (self.site/"torch-1.0.dist-info").mkdir()
        (self.p/"requirements.txt").write_text("torch")
        row=self.row()
        n.dependencies(self.root,[row])
        self.assertEqual(row.requirements[0][2],"unknown")

    def test_incomplete(self):
        (self.p/".git").mkdir()
        row=self.row(shutil.which("git"))
        self.assertTrue(row.git)
        self.assertIsNone(row.dirty)
        with self.assertRaises(ValueError):
            n.verify(self.root,row,shutil.which("git"),True)

    def git(self, path):
        git=shutil.which("git")
        if not git:
            self.skipTest("git")
        for args in (["init","-b","main"],["add","."],["-c","user.name=test","-c","user.email=test@example.invalid",
                        "commit","-m","test"],["remote","add","origin","https://example.invalid/lab/node.git"]):
            # Windows patch.dict(os.environ) can drop empty values from the native
            # environment, including Git config entries. Preserve the full mapping.
            result = subprocess.run([git,*args],cwd=path,env=dict(os.environ),capture_output=True)
            self.assertEqual(result.returncode,0,result.stderr)
        return git

    def test_git_roundtrip(self):
        git=self.git(self.p)
        row=self.row(git)
        self.assertFalse(row.dirty)
        self.assertTrue(row.commit)
        self.assertEqual(row.branch,"main")
        self.assertEqual(row.url,"https://example.invalid/lab/node")
        self.assertEqual(row.update,"")
        (self.p/"file.txt").write_text("untracked")
        row=self.row(git)
        self.assertTrue(row.dirty)
        with self.assertRaises(ValueError):
            n.verify(self.root,row,git,True)
        before=digest(self.p)
        item=n.move_to_bin(self.root,row)
        n.take(self.root,item)
        self.assertEqual(digest(self.p),before)
        n.take(self.root,n.move_to_bin(self.root,self.row(git)),True)

    def test_reinstall(self):
        git=self.git(self.p)
        fresh=self.root/n.BIN/("new-"+uuid4().hex)
        fresh.mkdir(parents=True)
        (fresh/"new").touch()
        self.git(fresh)
        n.swap(self.root,self.row(git),fresh,git)
        self.assertTrue((self.p/"new").exists())
        self.assertEqual(n.trash(self.root)[0][0]["reason"],"reinstall")

    @unittest.skipUnless(os.name=="nt","NTFS")
    def test_junction(self):
        import _winapi
        junction=self.p/"nested"
        _winapi.CreateJunction(str(self.other),str(junction))
        try:
            self.assertTrue(self.row().error)
            with self.assertRaises(ValueError):
                n.move_to_bin(self.root,self.row())
            self.assertEqual((self.other/"data").read_text(),"keep")
        finally:
            junction.rmdir()

    @unittest.skipUnless(os.name=="nt","NTFS")
    def test_locked(self):
        k=ctypes.windll.kernel32
        k.CreateFileW.restype=ctypes.c_void_p
        handle=k.CreateFileW(str(self.p/"__init__.py"),0x80000000,1,None,3,0,None)
        self.assertNotIn(handle,(None,ctypes.c_void_p(-1).value))
        try:
            with self.assertRaises(OSError):
                n.move_to_bin(self.root,self.row())
            self.assertTrue(self.p.exists())
        finally:
            k.CloseHandle(ctypes.c_void_p(handle))
