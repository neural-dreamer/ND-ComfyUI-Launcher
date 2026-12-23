# SPDX-License-Identifier: GPL-3.0-or-later
import base64
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import nd_envcheck as e
from nd_operations import build_id


class ProbeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.snap = SimpleNamespace(root=self.root, target=SimpleNamespace(build_id=build_id(self.root)))
        self.exe = self.root/"python_embeded/python.exe"
        self.exe.parent.mkdir()

    def pip(self, rc, text):
        with patch.object(e, "_invoke", return_value=(None, rc, text)):
            return e._pip(self.exe)

    def test_pip_exit_codes(self):
        for rc, text, state in ((0, "No broken requirements found.", "ok"), (0, "", "check_failed"),
                                (77, "", "pip_missing"), (1, "", "check_failed"), (2, "stderr", "check_failed"),
                                (1, "unrecognized", "incomplete")):
            self.assertEqual(self.pip(rc, text), dict(status=state, issues=[]))

    def test_pip_conflict_and_missing(self):
        result = self.pip(1, "kernels 0.19.1 has requirement huggingface-hub>=1.32.0, but you have huggingface-hub 0.36.2.\n"
                          "puccinialin 0.1.14 has requirement filelock<4.0.0,>=3.19.1, but you have filelock 4.4.1.\n"
                          "pkg 1.2 requires dep, which is not installed.")
        self.assertEqual(result["status"], "issues")
        self.assertEqual([r["kind"] for r in result["issues"]], ["conflict","conflict","missing"])
        self.assertEqual(result["issues"][1]["required"], "<4.0.0,>=3.19.1")
        self.assertIsNone(result["issues"][-1]["installed"])

    def test_no_unsanitized_pip_output_and_limit(self):
        bad = ["nd4_abc 1.0 requires demo, which is not installed.", "secret 1 requires x, which is not installed.",
               "demo 1 has requirement dep>=1.0, but you have other 1.1.", "hf-private 1.0 requires demo, which is not installed.", r"C:\Users\private", "https://host/key"]
        self.assertEqual(self.pip(1, "\n".join(bad)), dict(status="incomplete", issues=[]))
        result = self.pip(1, "test 1 requires foo, which is not installed.\n"*100)
        self.assertEqual((result["status"], len(result["issues"])), ("incomplete", e.MAX_ISSUES))

    def test_incomplete_output_timeout_and_nonzero_exit(self):
        real = Path(sys.executable)
        with patch.object(e, "TIMEOUT", .2):
            self.assertEqual(e._invoke(real, "import time; time.sleep(10)")[0], "timeout")
        self.assertEqual(e._invoke(real, "print('x'*200000)")[0], "incomplete")
        self.assertEqual(e._invoke(real, "raise SystemExit(3)"), (None, 3, ""))

    def test_real_record_comparison(self):
        # A fake native module and local wheel metadata exercise the child script, including actual file hashing.
        path = self.root/"cv2/cv2.pyd"
        path.parent.mkdir()
        path.write_bytes(b"binary")
        digest = base64.urlsafe_b64encode(hashlib.sha256(b"binary").digest()).decode().rstrip("=")
        preamble = ("import sys,types\nsys.path[:]=[" + repr(str(self.root)) +
                    "] + [p for p in sys.path if 'site-packages' not in p]\n"
                    "sys.modules['cv2']=types.SimpleNamespace(__file__=" + repr(str(path)) + ",__version__='5.0.0')\n")
        def dist(name, value):
            folder = self.root/(name.replace("-", "_")+"-1.0.dist-info")
            folder.mkdir(exist_ok=True)
            (folder/"METADATA").write_text("Name: "+name+"\nVersion: 1.0\n")
            (folder/"RECORD").write_text("cv2/cv2.pyd,"+value+",6\n")
        real = Path(sys.executable)
        with patch.object(e, "_NATIVE", preamble+e._NATIVE):
            dist("opencv-python", "sha256="+digest)
            dist("opencv-contrib-python", "sha256="+"a"*43)
            self.assertEqual(e._native(real,"cv2")["supplier"], "opencv-python")
            dist("opencv-contrib-python","sha256="+digest)
            self.assertEqual(e._native(real,"cv2")["attribution"], "ambiguous")
            dist("opencv-contrib-python","")
            self.assertEqual(e._native(real,"cv2")["attribution"], "unverified")
            path.write_bytes(b"changed")
            self.assertIsNone(e._native(real,"cv2")["supplier"])

    def native(self, **options):
        data = dict(status="ok", version="1.2.3",
                    candidates=[dict(name="onnxruntime-gpu",version="1.2.3",record="match")])
        data.update(options)
        with patch.object(e, "_invoke", return_value=(None,0,"ignored\nND_ENV="+json.dumps(data))):
            return e._native(self.exe,"onnxruntime")

    def test_provider_independent_from_package(self):
        self.assertTrue(self.native(providers=["CUDAExecutionProvider"])["cuda"])
        self.assertFalse(self.native(providers=["CPUExecutionProvider"])["cuda"])
        self.assertIsNone(self.native(providers=[])["cuda"])
        self.assertIsNone(self.native(status="import_failed")["supplier"])
        self.assertIsNone(self.native(status="missing")["cuda"])

    def test_mixed_dll_reports_partial_even_if_pyd_known(self):
        row=dict(name="onnxruntime-gpu", version="1.2.3", record="match", dll_record="different")
        mod=self.native(providers=["CPUExecutionProvider"],candidates=[row])
        self.assertEqual(mod["supplier"],"onnxruntime-gpu")
        self.assertEqual(mod["candidates"],[row])
        self.exe.write_bytes(b"test")
        with patch.object(e,"_native",return_value=mod), patch.object(e,"_pip",return_value={"status":"ok"}):
            self.assertEqual(e.run(self.snap)["status"],"partial")
        self.assertEqual(self.native(candidates=[dict(row,dll_record="invalid")])["status"],"check_failed")

    def test_sanitize_protocol(self):
        result = self.native(providers=["C:/token"],version="user/key",extra="secret")
        self.assertIsNone(result["providers"])
        self.assertIsNone(result["version"])
        self.assertNotIn("secret",str(result))
        self.assertEqual(self.native(candidates=[dict(name="untrusted",record="match")])["status"],"check_failed")
        for value in ((None, 0, "bad json"), (None, 1, "ND_ENV={}"), ("timeout", None, "")):
            with patch.object(e, "_invoke", return_value=value):
                self.assertEqual(e._native(self.exe,"cv2")["status"], value[0] or "check_failed")

    def test_absent_empty_linked_and_busy(self):
        with patch.object(e,"_invoke") as invoke:
            self.assertEqual(e.run(self.snap)["reason"],"python_missing")
            self.exe.touch()
            self.assertEqual(e.run(self.snap)["reason"],"empty_python")
            with patch("nd_inventory.linked",return_value=True):
                self.assertEqual(e.run(self.snap)["reason"],"access_restricted")
            with e._BUSY:
                self.assertEqual(e.run(self.snap)["reason"],"busy")
            self.snap.target.build_id = "changed"
            self.assertEqual(e.run(self.snap)["reason"],"wrong_build")
            invoke.assert_not_called()

    def test_partial_keeps_independent_results_and_interrupt(self):
        self.exe.write_bytes(b"fixture")
        with patch.object(e,"_invoke",side_effect=[(None,0,"No broken requirements found."),
                                                 ("timeout",None,""), (None,2,"")]):
            result=e.run(self.snap)
            self.assertEqual(result["status"],"partial")
            self.assertEqual(result["pip"]["status"],"ok")
            self.assertEqual(result["onnxruntime"]["status"],"timeout")
            self.assertEqual(result["cv2"]["status"],"check_failed")
        with self.assertRaises(ValueError):
            e.run(self.snap, lambda: (_ for _ in ()).throw(ValueError()))
        self.assertFalse(e._BUSY.locked())
